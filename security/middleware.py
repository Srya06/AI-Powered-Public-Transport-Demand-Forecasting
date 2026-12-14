"""
NATIPS — Security Middleware (Headers, Sliding-Window Rate Limiter, CSRF Check, Sanitizers)
"""

import html
import re
import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Tuple
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from config import (
    ADMIN_RATE_LIMIT_PER_MINUTE,
    ALLOWED_ORIGINS,
    AUTH_COOKIE_NAME,
    LOGIN_RATE_LIMIT_PER_MINUTE,
    RATE_LIMIT_PER_MINUTE,
    SCRAPER_REFRESH_LIMIT_PER_MINUTE,
)

# ─────────────────────────────────────────────────────────────
# TEXT & URL SANITIZERS (Server-side XSS / Injection Defense)
# ─────────────────────────────────────────────────────────────
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CTRL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def sanitize_text(value: str, max_len: int = 300) -> str:
    """Strip HTML tags, control chars, and normalize whitespace on external/user text."""
    if not isinstance(value, str):
        value = str(value or "")
    cleaned = html.unescape(value)
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    cleaned = _CTRL_CHAR_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_len]


def sanitize_url(url: str) -> str:
    """Allow strictly http:// or https:// URLs; block javascript:, data:, vbscript:, etc."""
    if not isinstance(url, str):
        return ""
    u = url.strip()
    if not u:
        return ""
    try:
        parsed = urlparse(u)
        if parsed.scheme.lower() in ("http", "https") and parsed.netloc:
            return u[:500]
    except Exception:
        pass
    return ""


# ─────────────────────────────────────────────────────────────
# SLIDING-WINDOW RATE LIMITER
# ─────────────────────────────────────────────────────────────
class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-IP sliding-window rate limiter with auto-pruning."""

    def __init__(self, window_sec: int = 60, max_buckets: int = 10000):
        self.window_sec = window_sec
        self.max_buckets = max_buckets
        self._buckets: Dict[Tuple[str, str], Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._blocked_total = 0

    def check(self, key: str, bucket: str, limit: int) -> Tuple[bool, int, int]:
        """Returns (allowed, remaining, retry_after_sec)."""
        now = time.monotonic()
        cutoff = now - self.window_sec
        bkey = (bucket, key)

        with self._lock:
            if len(self._buckets) > self.max_buckets:
                # Prune oldest empty/expired keys to prevent memory exhaustion
                stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] < cutoff]
                for k in stale:
                    del self._buckets[k]

            dq = self._buckets[bkey]
            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                self._blocked_total += 1
                retry_after = max(1, int(self.window_sec - (now - dq[0])) + 1)
                return False, 0, retry_after

            dq.append(now)
            remaining = max(0, limit - len(dq))
            return True, remaining, 0

    def stats(self) -> Dict:
        with self._lock:
            return {
                "active_buckets": len(self._buckets),
                "total_blocked_requests": self._blocked_total,
            }


rate_limiter = SlidingWindowRateLimiter(window_sec=60)


# ─────────────────────────────────────────────────────────────
# SECURITY HEADERS + RATE LIMIT + CSRF MIDDLEWARE
# ─────────────────────────────────────────────────────────────
CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://unpkg.com https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://unpkg.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob: https://*.tile.openstreetmap.org https://*.basemaps.cartocdn.com https://unpkg.com; "
    "connect-src 'self' ws: wss:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none';"
)


class SecurityMiddleware(BaseHTTPMiddleware):
    """Unified security middleware enforcing rate limits, CSRF origin checks, and HTTP headers."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        method = request.method.upper()
        client_ip = request.client.host if request.client else "unknown"

        # ── 1. Block direct access to sensitive hidden/source paths ──
        lower_path = path.lower()
        blocked_fragments = (
            "/.env", "/.git", "/database/", "/security/", "/scratch/",
            ".sqlite", ".db", ".sql", ".pkl", ".py",
        )
        if any(frag in lower_path for frag in blocked_fragments) and not lower_path.startswith("/api/"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})

        # ── 2. Per-route Rate Limiting ──
        rl_limit = None
        rl_bucket = None
        if path == "/api/auth/login" and method == "POST":
            rl_bucket, rl_limit = "login", LOGIN_RATE_LIMIT_PER_MINUTE
        elif path.startswith("/api/admin"):
            rl_bucket, rl_limit = "admin", ADMIN_RATE_LIMIT_PER_MINUTE
        elif path.startswith("/api/") and request.query_params.get("force", "").lower() == "true":
            rl_bucket, rl_limit = "scraper_force", SCRAPER_REFRESH_LIMIT_PER_MINUTE
        elif path.startswith("/api/"):
            rl_bucket, rl_limit = "api", RATE_LIMIT_PER_MINUTE

        rl_remaining = None
        if rl_bucket and rl_limit:
            allowed, rl_remaining, retry_after = rate_limiter.check(client_ip, rl_bucket, rl_limit)
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    content={"detail": f"Rate limit exceeded. Retry in {retry_after} seconds."},
                    headers={
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Limit": str(rl_limit),
                        "X-RateLimit-Remaining": "0",
                    },
                )

        # ── 3. CSRF Origin / Custom Header Check on Cookie-Authed Mutations ──
        if (
            method in ("POST", "PUT", "PATCH", "DELETE")
            and path.startswith("/api/")
            and path != "/api/auth/login"
            and AUTH_COOKIE_NAME in request.cookies
        ):
            origin = (request.headers.get("origin") or "").rstrip("/")
            referer = request.headers.get("referer") or ""
            x_req_with = request.headers.get("x-requested-with", "")
            origin_ok = origin in ALLOWED_ORIGINS if origin else False
            referer_ok = any(referer.startswith(o) for o in ALLOWED_ORIGINS) if referer else False
            header_ok = x_req_with.lower() == "xmlhttprequest"

            # Reject cross-origin requests where neither Origin nor Referer is trusted
            if origin and not origin_ok:
                return JSONResponse(status_code=403, content={"detail": "CSRF validation failed: untrusted origin."})
            if not origin_ok and not referer_ok and not header_ok:
                return JSONResponse(status_code=403, content={"detail": "CSRF validation failed: missing trusted header."})

        # ── 4. Execute downstream handler ──
        response = await call_next(request)

        # ── 5. Attach hardened HTTP Security Headers ──
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=(), payment=()"
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["Content-Security-Policy"] = CSP_POLICY
        response.headers["Server"] = "NATIPS-Gateway"

        if path.startswith("/api/auth") or path.startswith("/api/admin"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
            response.headers["Pragma"] = "no-cache"

        if rl_limit is not None and rl_remaining is not None:
            response.headers["X-RateLimit-Limit"] = str(rl_limit)
            response.headers["X-RateLimit-Remaining"] = str(rl_remaining)

        return response

