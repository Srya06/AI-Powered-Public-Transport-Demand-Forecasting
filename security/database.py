"""
NATIPS — Secure SQLite Database Layer (Users, RBAC, Token Revocation, Audit Logs)

Security Guarantees:
- 100% parameterized SQL queries (zero string interpolation -> immune to SQL injection).
- Passwords stored exclusively as salted bcrypt hashes (never plaintext).
- Strict CHECK constraints on roles ('admin', 'operator', 'viewer').
- Account lockout tracking for brute-force mitigation.
- WAL journal mode + foreign keys enforced.
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import bcrypt

from config import DATABASE_PATH

VALID_ROLES = ("admin", "operator", "viewer")
LOCKOUT_THRESHOLD = 5
LOCKOUT_MINUTES = 15


def hash_password(plain_password: str) -> str:
    """Hash a password with bcrypt (12 rounds, unique cryptographic salt)."""
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Constant-time bcrypt password verification."""
    if not plain_password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            password_hash.encode("utf-8"),
        )
    except Exception:
        return False


@contextmanager
def get_db():
    """Yield a hardened SQLite connection with row_factory and auto-commit/rollback."""
    os.makedirs(os.path.dirname(DATABASE_PATH), exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Initialize security schema and bootstrap initial accounts from .env (only once)."""
    with get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id                    INTEGER PRIMARY KEY AUTOINCREMENT,
                username              TEXT    NOT NULL UNIQUE COLLATE NOCASE,
                full_name             TEXT    NOT NULL,
                role                  TEXT    NOT NULL CHECK (role IN ('admin', 'operator', 'viewer')),
                password_hash         TEXT    NOT NULL,
                is_active             INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                failed_login_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until          TEXT    DEFAULT NULL,
                created_at            TEXT    NOT NULL,
                last_login            TEXT    DEFAULT NULL
            );

            CREATE TABLE IF NOT EXISTS revoked_tokens (
                jti        TEXT PRIMARY KEY,
                expires_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp   TEXT NOT NULL,
                username    TEXT NOT NULL,
                role        TEXT NOT NULL,
                action      TEXT NOT NULL,
                endpoint    TEXT NOT NULL,
                ip_address  TEXT NOT NULL,
                status_code INTEGER NOT NULL,
                details     TEXT DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_logs (timestamp DESC);
            CREATE INDEX IF NOT EXISTS idx_revoked_expires ON revoked_tokens (expires_at);
            """
        )

        # Bootstrap initial accounts ONLY when users table is empty
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count == 0:
            now_iso = datetime.now(timezone.utc).isoformat()
            bootstrap_specs = [
                (
                    os.getenv("ADMIN_USERNAME", "admin").strip(),
                    "System Administrator",
                    "admin",
                    os.getenv("ADMIN_PASSWORD", "").strip(),
                ),
                (
                    os.getenv("OPERATOR_USERNAME", "operator").strip(),
                    "Transit Operations Officer",
                    "operator",
                    os.getenv("OPERATOR_PASSWORD", "").strip(),
                ),
                (
                    os.getenv("VIEWER_USERNAME", "analyst").strip(),
                    "Data Science Analyst",
                    "viewer",
                    os.getenv("VIEWER_PASSWORD", "").strip(),
                ),
            ]
            for uname, fname, role, pw in bootstrap_specs:
                if uname and pw and not pw.startswith("CHANGE_ME"):
                    conn.execute(
                        """
                        INSERT INTO users (username, full_name, role, password_hash, is_active, created_at)
                        VALUES (?, ?, ?, ?, 1, ?)
                        """,
                        (uname.lower(), fname, role, hash_password(pw), now_iso),
                    )


def get_user_by_username(username: str) -> Optional[Dict]:
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT id, username, full_name, role, password_hash, is_active,
                   failed_login_attempts, locked_until, created_at, last_login
            FROM users WHERE username = ?
            """,
            (username.strip().lower(),),
        ).fetchone()
        return dict(row) if row else None


def list_users() -> List[Dict]:
    """Return user list strictly omitting password hashes."""
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT id, username, full_name, role, is_active,
                   failed_login_attempts, locked_until, created_at, last_login
            FROM users ORDER BY id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def create_user(username: str, full_name: str, role: str, plain_password: str) -> Dict:
    if role not in VALID_ROLES:
        raise ValueError("Invalid role")
    now_iso = datetime.now(timezone.utc).isoformat()
    pw_hash = hash_password(plain_password)
    uname = username.strip().lower()
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO users (username, full_name, role, password_hash, is_active, created_at)
            VALUES (?, ?, ?, ?, 1, ?)
            """,
            (uname, full_name.strip(), role, pw_hash, now_iso),
        )
        row = conn.execute(
            "SELECT id, username, full_name, role, is_active, created_at FROM users WHERE username = ?",
            (uname,),
        ).fetchone()
        return dict(row)


def update_user_role_status(
    username: str,
    role: Optional[str] = None,
    is_active: Optional[bool] = None,
) -> Optional[Dict]:
    uname = username.strip().lower()
    with get_db() as conn:
        existing = conn.execute(
            "SELECT id, role, is_active FROM users WHERE username = ?",
            (uname,),
        ).fetchone()
        if not existing:
            return None
        new_role = role if role in VALID_ROLES else existing["role"]
        new_active = int(is_active) if is_active is not None else existing["is_active"]
        conn.execute(
            """
            UPDATE users
            SET role = ?, is_active = ?,
                failed_login_attempts = CASE WHEN ? = 1 THEN 0 ELSE failed_login_attempts END,
                locked_until = CASE WHEN ? = 1 THEN NULL ELSE locked_until END
            WHERE username = ?
            """,
            (new_role, new_active, new_active, new_active, uname),
        )
        row = conn.execute(
            "SELECT id, username, full_name, role, is_active, created_at, last_login FROM users WHERE username = ?",
            (uname,),
        ).fetchone()
        return dict(row)


def update_user_password(username: str, new_plain_password: str) -> bool:
    uname = username.strip().lower()
    pw_hash = hash_password(new_plain_password)
    with get_db() as conn:
        cur = conn.execute(
            "UPDATE users SET password_hash = ?, failed_login_attempts = 0, locked_until = NULL WHERE username = ?",
            (pw_hash, uname),
        )
        return cur.rowcount > 0


def delete_user(username: str) -> bool:
    uname = username.strip().lower()
    with get_db() as conn:
        cur = conn.execute("DELETE FROM users WHERE username = ?", (uname,))
        return cur.rowcount > 0


def record_failed_login(username: str) -> None:
    uname = username.strip().lower()
    with get_db() as conn:
        row = conn.execute(
            "SELECT failed_login_attempts FROM users WHERE username = ?",
            (uname,),
        ).fetchone()
        if not row:
            return
        attempts = int(row["failed_login_attempts"]) + 1
        locked_until = None
        if attempts >= LOCKOUT_THRESHOLD:
            locked_until = (datetime.now(timezone.utc) + timedelta(minutes=LOCKOUT_MINUTES)).isoformat()
        conn.execute(
            "UPDATE users SET failed_login_attempts = ?, locked_until = ? WHERE username = ?",
            (attempts, locked_until, uname),
        )


def record_successful_login(username: str) -> None:
    uname = username.strip().lower()
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute(
            "UPDATE users SET failed_login_attempts = 0, locked_until = NULL, last_login = ? WHERE username = ?",
            (now_iso, uname),
        )


def revoke_token(jti: str, expires_at_iso: str) -> None:
    with get_db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO revoked_tokens (jti, expires_at) VALUES (?, ?)",
            (jti, expires_at_iso),
        )
        # Opportunistically clean up expired revoked tokens
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute("DELETE FROM revoked_tokens WHERE expires_at < ?", (now_iso,))


def is_token_revoked(jti: str) -> bool:
    with get_db() as conn:
        row = conn.execute(
            "SELECT 1 FROM revoked_tokens WHERE jti = ?",
            (jti,),
        ).fetchone()
        return row is not None


def log_audit(
    username: str,
    role: str,
    action: str,
    endpoint: str,
    ip_address: str,
    status_code: int,
    details: str = "",
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (timestamp, username, role, action, endpoint, ip_address, status_code, details)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now_iso,
                    username[:64],
                    role[:24],
                    action[:64],
                    endpoint[:128],
                    ip_address[:64],
                    int(status_code),
                    details[:300],
                ),
            )
    except Exception:
        # Never crash primary request if audit log write transiently fails
        pass


def get_audit_logs(limit: int = 100) -> List[Dict]:
    safe_limit = max(1, min(int(limit), 500))
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT id, timestamp, username, role, action, endpoint, ip_address, status_code, details
            FROM audit_logs ORDER BY id DESC LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
        return [dict(r) for r in rows]

