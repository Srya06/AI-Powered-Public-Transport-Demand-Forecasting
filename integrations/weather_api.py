"""
NATIPS — OpenWeatherMap API Integration

Fetches live weather data for target cities and converts it into
demand adjustment signals for the Weather Intelligence Agent.

Free API: https://openweathermap.org/api (1,000 calls/day on free tier)
Set OPENWEATHER_API_KEY in your .env file to enable live data.
Falls back to mock weather data if key is absent.
"""

import random
import requests
from datetime import datetime
from typing import Dict, Optional, List

from config import OPENWEATHER_API_KEY, TARGET_CITIES, SCRAPER_TIMEOUT_SEC, FEATURE_LIVE_WEATHER

# ─────────────────────────────────────────────────────────────
# WEATHER → TRANSIT DEMAND MAPPING
# ─────────────────────────────────────────────────────────────

CONDITION_MAP = [
    # (OWM weather id range, label, demand_factor, imd_alert)
    (range(200, 300), "Thunderstorm",   0.78, "IMD Thunderstorm Warning"),
    (range(300, 400), "Drizzle",        0.92, None),
    (range(500, 502), "Light Rain",     0.93, None),
    (range(502, 510), "Heavy Rain",     0.82, "IMD Heavy Rain Alert"),
    (range(511, 532), "Extreme Rain",   0.70, "IMD Red Alert — Extreme Rainfall"),
    (range(600, 700), "Snow",           0.85, "IMD Cold Wave Advisory"),
    (range(700, 800), "Haze/Fog",       0.90, "Visibility Advisory"),
    (range(800, 801), "Clear",          1.00, None),
    (range(801, 810), "Cloudy",         1.01, None),
]


def _map_condition(weather_id: int) -> Dict:
    for cond_range, label, factor, alert in CONDITION_MAP:
        if weather_id in cond_range:
            return {"label": label, "demand_factor": factor, "imd_alert": alert}
    return {"label": "Unknown",  "demand_factor": 1.00, "imd_alert": None}


# ─────────────────────────────────────────────────────────────
# MOCK WEATHER — Always works without API key
# ─────────────────────────────────────────────────────────────

MOCK_CONDITIONS = [
    {"condition": "Clear",        "demand_factor": 1.00, "imd_alert": None},
    {"condition": "Partly Cloudy","demand_factor": 1.01, "imd_alert": None},
    {"condition": "Light Rain",   "demand_factor": 0.93, "imd_alert": None},
    {"condition": "Heavy Rain",   "demand_factor": 0.82, "imd_alert": "IMD Heavy Rain Alert"},
    {"condition": "Thunderstorm", "demand_factor": 0.78, "imd_alert": "IMD Thunderstorm Warning"},
]

def _mock_weather(city_name: str) -> Dict:
    """Return plausible mock weather for any city."""
    # Weight towards clear/partly-cloudy to avoid always showing alerts
    weights = [0.40, 0.30, 0.18, 0.08, 0.04]
    choice = random.choices(MOCK_CONDITIONS, weights=weights)[0]
    temp     = round(random.uniform(22, 36), 1)
    humidity = round(random.uniform(55, 88), 1)
    windspeed= round(random.uniform(5, 28), 1)

    return {
        "city":          city_name,
        "temperature_c": temp,
        "feels_like_c":  round(temp - random.uniform(0, 3), 1),
        "humidity_pct":  humidity,
        "wind_kmh":      windspeed,
        "condition":     choice["condition"],
        "demand_factor": choice["demand_factor"],
        "imd_alert":     choice["imd_alert"],
        "source":        "mock",
        "fetched_at":    datetime.now().strftime("%H:%M IST"),
    }


# ─────────────────────────────────────────────────────────────
# LIVE OPENWEATHERMAP & OPEN-METEO FETCH
# ─────────────────────────────────────────────────────────────

OWM_BASE = "https://api.openweathermap.org/data/2.5/weather"

WMO_CODES = {
    0: ("Clear", 1.00, None),
    1: ("Mainly Clear", 1.00, None),
    2: ("Partly Cloudy", 1.01, None),
    3: ("Overcast", 1.01, None),
    45: ("Haze/Fog", 0.90, "Visibility Advisory"),
    48: ("Haze/Fog", 0.90, "Visibility Advisory"),
    51: ("Light Drizzle", 0.94, None),
    53: ("Drizzle", 0.92, None),
    55: ("Dense Drizzle", 0.90, None),
    61: ("Slight Rain", 0.93, None),
    63: ("Moderate Rain", 0.88, None),
    65: ("Heavy Rain", 0.82, "IMD Heavy Rain Alert"),
    80: ("Rain Showers", 0.90, None),
    81: ("Heavy Rain Showers", 0.82, "IMD Heavy Rain Alert"),
    82: ("Violent Rain Showers", 0.70, "IMD Red Alert — Extreme Rainfall"),
    95: ("Thunderstorm", 0.78, "IMD Thunderstorm Warning"),
    96: ("Thunderstorm with Hail", 0.72, "IMD Severe Thunderstorm Warning"),
    99: ("Heavy Thunderstorm", 0.70, "IMD Red Alert — Extreme Rainfall"),
}

def _fetch_open_meteo(city_name: str, lat: float, lng: float) -> Optional[Dict]:
    """Fetch live real-time weather from Open-Meteo (free, no API key needed)."""
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lng}&current=temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m"
        )
        resp = requests.get(url, timeout=SCRAPER_TIMEOUT_SEC)
        if resp.status_code != 200:
            return None
        data = resp.json().get("current", {})
        code = data.get("weather_code", 0)
        label, demand_factor, alert = WMO_CODES.get(code, ("Partly Cloudy", 1.0, None))
        temp = data.get("temperature_2m", 25.0)
        humidity = data.get("relative_humidity_2m", 60)
        wind = data.get("wind_speed_10m", 10.0)

        return {
            "city":          city_name,
            "temperature_c": round(temp, 1),
            "feels_like_c":  round(temp - 1.0, 1),
            "humidity_pct":  humidity,
            "wind_kmh":      round(wind, 1),
            "condition":     label,
            "demand_factor": demand_factor,
            "imd_alert":     alert,
            "source":        "open-meteo",
            "fetched_at":    datetime.now().strftime("%H:%M IST"),
        }
    except Exception:
        return None

def _fetch_live_weather(city_name: str, owm_city_id: int) -> Optional[Dict]:
    """
    Fetch live weather from OpenWeatherMap by city ID.
    Returns None on any failure so the caller can fall back to mock.
    """
    if not FEATURE_LIVE_WEATHER:
        return None

    try:
        resp = requests.get(
            OWM_BASE,
            params={
                "id":    owm_city_id,
                "appid": OPENWEATHER_API_KEY,
                "units": "metric",
            },
            timeout=SCRAPER_TIMEOUT_SEC,
        )
        if resp.status_code != 200:
            return None

        data = resp.json()
        weather_id = data["weather"][0]["id"]
        cond       = _map_condition(weather_id)
        temp       = data["main"]["temp"]

        return {
            "city":          city_name,
            "temperature_c": round(temp, 1),
            "feels_like_c":  round(data["main"]["feels_like"], 1),
            "humidity_pct":  data["main"]["humidity"],
            "wind_kmh":      round(data["wind"]["speed"] * 3.6, 1),
            "condition":     cond["label"],
            "demand_factor": cond["demand_factor"],
            "imd_alert":     cond["imd_alert"],
            "source":        "openweathermap",
            "fetched_at":    datetime.now().strftime("%H:%M IST"),
        }
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────
# PUBLIC API
# ─────────────────────────────────────────────────────────────

_WEATHER_CACHE: Dict[str, tuple] = {}
WEATHER_CACHE_TTL = 180   # 3 minutes

def get_weather(city_name: str, force: bool = False) -> Dict:
    """
    Get current weather for a city.
    Uses live OWM (if key present) or Open-Meteo (free live data); falls back to mock.
    """
    key = city_name.strip().lower()
    now = datetime.now()
    if not force and key in _WEATHER_CACHE:
        ts, data = _WEATHER_CACHE[key]
        if (now - ts).total_seconds() < WEATHER_CACHE_TTL:
            return data

    city_meta = next(
        (c for c in TARGET_CITIES if c["name"].lower() == city_name.lower()),
        TARGET_CITIES[0]
    )
    # 1. Try OpenWeatherMap if key is provided
    live = _fetch_live_weather(city_meta["name"], city_meta["owm_id"])
    if live:
        _WEATHER_CACHE[key] = (now, live)
        return live

    # 2. Try Open-Meteo (100% free live weather, no key required)
    live_free = _fetch_open_meteo(city_meta["name"], city_meta["lat"], city_meta["lng"])
    if live_free:
        _WEATHER_CACHE[key] = (now, live_free)
        return live_free

    # 3. Fallback to mock only if offline
    mock = _mock_weather(city_meta["name"])
    _WEATHER_CACHE[key] = (now, mock)
    return mock


def get_all_cities_weather(force: bool = False) -> List[Dict]:
    """Fetch weather for all configured target cities."""
    return [get_weather(c["name"], force=force) for c in TARGET_CITIES]


def get_demand_factor(city_name: str = "Bengaluru") -> float:
    """Return the weather-driven demand adjustment factor (e.g. 0.82 = 18% drop)."""
    return get_weather(city_name)["demand_factor"]


# ─────────────────────────────────────────────────────────────
# CLI DEMO
# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    key_status = "LIVE (OWM)" if FEATURE_LIVE_WEATHER else "MOCK (set OPENWEATHER_API_KEY in .env)"
    print(f"=== Weather API Demo — Source: {key_status} ===")
    for city in TARGET_CITIES[:3]:
        w = get_weather(city["name"])
        alert = f" ⚠️ {w['imd_alert']}" if w["imd_alert"] else ""
        print(f"  {w['city']}: {w['condition']}, {w['temperature_c']}°C, "
              f"Demand factor: {w['demand_factor']:.0%}{alert}")
