"""
NATIPS — Central Configuration (Security Hardened)
All API keys, secrets, and environment settings are loaded strictly from
environment variables / .env (NEVER hardcoded in source).
"""

import os
import secrets
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ─────────────────────────────────────────────────────────────
# SERVER & DEBUG CONFIG
# ─────────────────────────────────────────────────────────────
DEBUG        = os.getenv("DEBUG", "false").strip().lower() == "true"
FASTAPI_PORT = int(os.getenv("FASTAPI_PORT", 8000))
HOST         = os.getenv("HOST", "127.0.0.1")

# ─────────────────────────────────────────────────────────────
# SECURITY, AUTH & CORS CONFIG
# ─────────────────────────────────────────────────────────────
_env_jwt_secret = os.getenv("JWT_SECRET_KEY", "").strip()
if not _env_jwt_secret or _env_jwt_secret.startswith("CHANGE_ME"):
    # Cryptographically random ephemeral secret if not configured in .env
    JWT_SECRET_KEY = secrets.token_hex(32)
    JWT_SECRET_EPHEMERAL = True
else:
    JWT_SECRET_KEY = _env_jwt_secret
    JWT_SECRET_EPHEMERAL = False

JWT_ALGORITHM      = "HS256"
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", 480))
AUTH_COOKIE_NAME   = "natips_session"
AUTH_COOKIE_SECURE = os.getenv("AUTH_COOKIE_SECURE", "false").strip().lower() == "true"

# Strict CORS whitelist (NO wildcard '*' allowed with credentials)
_raw_origins = os.getenv(
    "ALLOWED_ORIGINS",
    "http://127.0.0.1:8000,http://localhost:8000",
)
ALLOWED_ORIGINS = [
    o.strip().rstrip("/")
    for o in _raw_origins.split(",")
    if o.strip() and o.strip() != "*"
]
if not ALLOWED_ORIGINS:
    ALLOWED_ORIGINS = ["http://127.0.0.1:8000", "http://localhost:8000"]

# Rate Limits (per IP per 60-second sliding window)
RATE_LIMIT_PER_MINUTE            = int(os.getenv("RATE_LIMIT_PER_MINUTE", 120))
LOGIN_RATE_LIMIT_PER_MINUTE      = int(os.getenv("LOGIN_RATE_LIMIT_PER_MINUTE", 10))
ADMIN_RATE_LIMIT_PER_MINUTE      = int(os.getenv("ADMIN_RATE_LIMIT_PER_MINUTE", 30))
SCRAPER_REFRESH_LIMIT_PER_MINUTE = int(os.getenv("SCRAPER_REFRESH_LIMIT_PER_MINUTE", 6))
MAX_WS_CONNECTIONS_PER_IP        = int(os.getenv("MAX_WS_CONNECTIONS_PER_IP", 5))

# Database path (SQLite security & audit store — gitignored)
DATABASE_PATH = os.getenv(
    "DATABASE_PATH",
    os.path.join(BASE_DIR, "database", "natips_secure.db"),
)

# ─────────────────────────────────────────────────────────────
# EXTERNAL API KEYS (loaded from .env, never logged or returned)
# ─────────────────────────────────────────────────────────────
OPENWEATHER_API_KEY = os.getenv("OPENWEATHER_API_KEY", "").strip()
NEWSAPI_KEY         = os.getenv("NEWSAPI_KEY", "").strip()
TOMTOM_API_KEY      = os.getenv("TOMTOM_API_KEY", "").strip()
GOOGLE_MAPS_KEY     = os.getenv("GOOGLE_MAPS_KEY", "").strip()

# ─────────────────────────────────────────────────────────────
# GTFS-REALTIME
# ─────────────────────────────────────────────────────────────
GTFS_RT_URL         = os.getenv("GTFS_RT_URL", "https://gtfsrt.prod.obanyc.com/vehiclePositions").strip()
GTFS_RT_ENABLED     = os.getenv("GTFS_RT_ENABLED", "false").strip().lower() == "true"
GTFS_RT_REFRESH_SEC = int(os.getenv("GTFS_RT_REFRESH_SEC", 15))

# ─────────────────────────────────────────────────────────────
# CITIES CONFIG (used by scrapers & strict input whitelisting)
# ─────────────────────────────────────────────────────────────
TARGET_CITIES = [
    {"name": "Bengaluru", "lat": 12.9716, "lng": 77.5946, "owm_id": 1277333},
    {"name": "Mysuru",    "lat": 12.2958, "lng": 76.6394, "owm_id": 1262321},
    {"name": "Mangaluru", "lat": 12.9141, "lng": 74.8560, "owm_id": 1263780},
    {"name": "Delhi",     "lat": 28.7041, "lng": 77.1025, "owm_id": 1273294},
    {"name": "Mumbai",    "lat": 19.0760, "lng": 72.8777, "owm_id": 1275339},
]

ALLOWED_CITY_SLUGS = {
    "bengaluru", "bangalore", "mysuru", "mysore",
    "mangaluru", "mangalore", "delhi", "mumbai",
}

# ─────────────────────────────────────────────────────────────
# SCRAPER & STREAM CONFIG
# ─────────────────────────────────────────────────────────────
SCRAPER_TIMEOUT_SEC    = int(os.getenv("SCRAPER_TIMEOUT_SEC", 8))
SCRAPER_CACHE_MIN      = int(os.getenv("SCRAPER_CACHE_MIN", 30))
WS_FLEET_INTERVAL_SEC  = float(os.getenv("WS_FLEET_INTERVAL_SEC", 2.0))
WS_VEHICLES_PER_CITY   = int(os.getenv("WS_VEHICLES_PER_CITY", 8))
EVENT_LARGE_ATTENDANCE = int(os.getenv("EVENT_LARGE_ATTENDANCE", 5000))

GOOGLE_NEWS_RSS = (
    "https://news.google.com/rss/search"
    "?q=india+transport+metro+bus+strike+delay"
    "&hl=en-IN&gl=IN&ceid=IN:en"
)

# ─────────────────────────────────────────────────────────────
# FEATURE FLAGS (booleans only — never expose raw key values)
# ─────────────────────────────────────────────────────────────
FEATURE_LIVE_WEATHER = bool(OPENWEATHER_API_KEY)
FEATURE_LIVE_GTFS    = GTFS_RT_ENABLED
FEATURE_LIVE_NEWS    = True
FEATURE_LIVE_EVENTS  = True
