"""
NATIPS — Central Configuration
All API keys, thresholds, and environment settings loaded from .env or defaults.
Set your API keys in a .env file at the project root:

    OPENWEATHER_API_KEY=your_key_here
    NEWSAPI_KEY=your_key_here
    GTFS_RT_URL=https://your-gtfs-rt-feed/vehicle-positions
"""

import os
from dotenv import load_dotenv

load_dotenv()

# ─────────────────────────────────────────────────────────────
# SERVER CONFIG
# ─────────────────────────────────────────────────────────────
FLASK_PORT    = int(os.getenv("FLASK_PORT",    5000))
FASTAPI_PORT  = int(os.getenv("FASTAPI_PORT",  8000))
HOST          = os.getenv("HOST", "127.0.0.1")

# ─────────────────────────────────────────────────────────────
# API KEYS  (set in .env, never hardcode)
# ─────────────────────────────────────────────────────────────
OPENWEATHER_API_KEY = os.getenv("OPENWEATHER_API_KEY", "")   # https://openweathermap.org/api
NEWSAPI_KEY         = os.getenv("NEWSAPI_KEY",          "")   # https://newsapi.org/
TOMTOM_API_KEY      = os.getenv("TOMTOM_API_KEY",       "")   # https://developer.tomtom.com/
GOOGLE_MAPS_KEY     = os.getenv("GOOGLE_MAPS_KEY",      "")   # Google Cloud Console

# ─────────────────────────────────────────────────────────────
# GTFS-REALTIME
# ─────────────────────────────────────────────────────────────
# MTA NYC vehicle positions — public, no auth required
GTFS_RT_URL     = os.getenv(
    "GTFS_RT_URL",
    "https://gtfsrt.prod.obanyc.com/vehiclePositions"
)
GTFS_RT_ENABLED = os.getenv("GTFS_RT_ENABLED", "false").lower() == "true"
GTFS_RT_REFRESH_SEC = int(os.getenv("GTFS_RT_REFRESH_SEC", 15))

# ─────────────────────────────────────────────────────────────
# CITIES CONFIG (used by scrapers & integrations)
# ─────────────────────────────────────────────────────────────
TARGET_CITIES = [
    {"name": "Bengaluru", "lat": 12.9716, "lng": 77.5946, "owm_id": 1277333},
    {"name": "Mysuru",    "lat": 12.2958, "lng": 76.6394, "owm_id": 1262321},
    {"name": "Mangaluru", "lat": 12.9141, "lng": 74.8560, "owm_id": 1263780},
    {"name": "Delhi",     "lat": 28.7041, "lng": 77.1025, "owm_id": 1273294},
    {"name": "Mumbai",    "lat": 19.0760, "lng": 72.8777, "owm_id": 1275339},
]

# ─────────────────────────────────────────────────────────────
# SCRAPER CONFIG
# ─────────────────────────────────────────────────────────────
SCRAPER_TIMEOUT_SEC  = int(os.getenv("SCRAPER_TIMEOUT_SEC", 8))
SCRAPER_CACHE_MIN    = int(os.getenv("SCRAPER_CACHE_MIN",   30))   # re-scrape interval

# Google News RSS — public, no key required
GOOGLE_NEWS_RSS = (
    "https://news.google.com/rss/search"
    "?q=india+transport+metro+bus+strike+delay"
    "&hl=en-IN&gl=IN&ceid=IN:en"
)

# ─────────────────────────────────────────────────────────────
# WEBSOCKET / STREAM CONFIG
# ─────────────────────────────────────────────────────────────
WS_FLEET_INTERVAL_SEC = float(os.getenv("WS_FLEET_INTERVAL_SEC", 2.0))
WS_VEHICLES_PER_CITY  = int(os.getenv("WS_VEHICLES_PER_CITY",    8))

# ─────────────────────────────────────────────────────────────
# DEMAND THRESHOLDS (mirrored from decision_engine.py for clarity)
# ─────────────────────────────────────────────────────────────
EVENT_LARGE_ATTENDANCE = int(os.getenv("EVENT_LARGE_ATTENDANCE", 5000))

# ─────────────────────────────────────────────────────────────
# FEATURE FLAGS
# ─────────────────────────────────────────────────────────────
FEATURE_LIVE_WEATHER  = bool(OPENWEATHER_API_KEY)
FEATURE_LIVE_GTFS     = GTFS_RT_ENABLED
FEATURE_LIVE_NEWS     = True      # Google News RSS — always on (no key needed)
FEATURE_LIVE_EVENTS   = True      # Public scraping — always on
