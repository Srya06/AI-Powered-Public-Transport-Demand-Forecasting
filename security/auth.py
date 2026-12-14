"""
NATIPS — Authentication & Role-Based Access Control (JWT + HttpOnly Cookies + RBAC)

Security Controls:
- Signed HS256 JWT tokens with unique jti (supports instant server-side revocation on logout).
- HttpOnly + SameSite=Lax session cookies (immune to JS/XSS token theft) + Bearer header support.
- Constant-time bcrypt password checks + account lockout enforcement.
- Strict Role-Based Access Control: viewer < operator < admin.
"""

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Tuple

import jwt
from fastapi import Depends, HTTPException, Request, Response, WebSocket, status

from config import (
    AUTH_COOKIE_NAME,
    AUTH_COOKIE_SECURE,
    JWT_ALGORITHM,
    JWT_EXPIRE_MINUTES,
    JWT_SECRET_KEY,
)
from security.database import (
    get_user_by_username,
    is_token_revoked,
    log_audit,
    record_failed_login,
    record_successful_login,
    revoke_token,
    verify_password,
)

JWT_ISSUER = "natips-auth"
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.\-]{3,32}$")


def get_client_ip(request: Request) -> str:
    """Safely extract client IP address."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def validate_password_strength(password: str) -> Tuple[bool, str]:
    """Enforce strong password policy."""
    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if len(password) > 128:
        return False, "Password must be 128 characters or fewer."
    if not re.search(r"[A-Z]", password):
        return False, "Password must include at least one uppercase letter."
    if not re.search(r"[a-z]", password):
        return False, "Password must include at least one lowercase letter."
    if not re.search(r"\d", password):
        return False, "Password must include at least one digit."
    if not re.search(r"[^A-Za-z0-9]", password):
        return False, "Password must include at least one special character."
    return True, "OK"


def create_access_token(username: str, role: str) -> Tuple[str, str, datetime]:
    """Generate a signed JWT with unique jti and expiration timestamp."""
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=JWT_EXPIRE_MINUTES)
    jti = uuid.uuid4().hex
    payload = {
        "sub": username,
        "role": role,
        "jti": jti,
        "iss": JWT_ISSUER,
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
    }
    token = jwt.encode(payload, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)
    return token, jti, expires


def decode_access_token(token: str) -> Optional[Dict]:
    """Decode and validate JWT signature, issuer, expiry, and revocation status."""
    if not token:
        return None
    try:
        payload = jwt.decode(
            token,
            JWT_SECRET_KEY,
            algorithms=[JWT_ALGORITHM],
            issuer=JWT_ISSUER,
            options={"require": ["sub", "role", "jti", "exp", "iat", "iss"]},
        )
    except jwt.PyJWTError:
        return None

    jti = payload.get("jti", "")
    if not jti or is_token_revoked(jti):
        return None
    return payload


def extract_token_from_request(request: Request) -> Optional[str]:
    """Extract JWT from HttpOnly cookie first, falling back to Authorization: Bearer header."""
    cookie_token = request.cookies.get(AUTH_COOKIE_NAME)
    if cookie_token:
        return cookie_token
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    return None


def set_auth_cookie(response: Response, token: str) -> None:
    """Attach JWT as an HttpOnly, SameSite=Lax cookie."""
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        max_age=JWT_EXPIRE_MINUTES * 60,
        httponly=True,
        secure=AUTH_COOKIE_SECURE,
        samesite="lax",
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    """Clear session cookie on logout."""
    response.delete_cookie(
        key=AUTH_COOKIE_NAME,
        httponly=True,
        secure=AUTH_COOKIE_SECURE,
        samesite="lax",
        path="/",
    )


def authenticate_user(username: str, password: str, ip_address: str) -> Dict:
    """Validate credentials with brute-force lockout protection and generic error messages."""
    uname = (username or "").strip().lower()
    user = get_user_by_username(uname)

    # Check account lockout first (if user exists)
    if user and user.get("locked_until"):
        try:
            lock_dt = datetime.fromisoformat(user["locked_until"])
            if datetime.now(timezone.utc) < lock_dt:
                log_audit(uname, user["role"], "LOGIN_LOCKED", "/api/auth/login", ip_address, 423, "Account temporarily locked")
                raise HTTPException(
                    status_code=status.HTTP_423_LOCKED,
                    detail="Account temporarily locked due to repeated failed login attempts. Try again later.",
                )
        except ValueError:
            pass

    if not user or not user["is_active"] or not verify_password(password, user["password_hash"]):
        if user:
            record_failed_login(uname)
        log_audit(uname or "anonymous", "unknown", "LOGIN_FAILED", "/api/auth/login", ip_address, 401, "Invalid credentials")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    record_successful_login(uname)
    log_audit(uname, user["role"], "LOGIN_SUCCESS", "/api/auth/login", ip_address, 200, "Session created")
    return user


async def get_current_user(request: Request) -> Dict:
    """FastAPI dependency: enforce valid authenticated session on protected routes."""
    token = extract_token_from_request(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = get_user_by_username(payload["sub"])
    if not user or not user["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is inactive or no longer exists.",
        )

    return {
        "id": user["id"],
        "username": user["username"],
        "full_name": user["full_name"],
        "role": user["role"],
        "jti": payload["jti"],
        "exp": payload["exp"],
    }


def require_roles(*allowed_roles: str):
    """FastAPI RBAC dependency factory — enforces least-privilege access per route."""
    async def _role_checker(
        request: Request,
        current_user: Dict = Depends(get_current_user),
    ) -> Dict:
        if current_user["role"] not in allowed_roles:
            log_audit(
                current_user["username"],
                current_user["role"],
                "ACCESS_DENIED",
                str(request.url.path),
                get_client_ip(request),
                403,
                f"Required roles: {','.join(allowed_roles)}",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions for this resource.",
            )
        return current_user

    return _role_checker


def revoke_user_token(current_user: Dict) -> None:
    """Revoke active token jti immediately."""
    exp_ts = current_user.get("exp")
    if exp_ts:
        exp_iso = datetime.fromtimestamp(exp_ts, tz=timezone.utc).isoformat()
    else:
        exp_iso = (datetime.now(timezone.utc) + timedelta(minutes=JWT_EXPIRE_MINUTES)).isoformat()
    revoke_token(current_user["jti"], exp_iso)


def authenticate_websocket(websocket: WebSocket) -> Optional[Dict]:
    """Authenticate WebSocket connection via HttpOnly cookie or query token."""
    token = websocket.cookies.get(AUTH_COOKIE_NAME)
    if not token:
        auth_header = websocket.headers.get("authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload:
        return None
    user = get_user_by_username(payload["sub"])
    if not user or not user["is_active"]:
        return None
    return {
        "username": user["username"],
        "role": user["role"],
    }

