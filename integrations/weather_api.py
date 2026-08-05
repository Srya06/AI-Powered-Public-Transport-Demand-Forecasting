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
# LIVE OPENWEATHERMAP FETCH
# ─────────────────────────────────────────────────────────────

OWM_BASE = "https://api.openweathermap.org/data/2.5/weather"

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

def get_weather(city_name: str) -> Dict:
    """
    Get current weather for a city.
    Uses live OWM data if API key is set; falls back to realistic mock.
    """
    city_meta = next(
        (c for c in TARGET_CITIES if c["name"].lower() == city_name.lower()),
        TARGET_CITIES[0]
    )
    live = _fetch_live_weather(city_meta["name"], city_meta["owm_id"])
    return live if live else _mock_weather(city_meta["name"])


def get_all_cities_weather() -> List[Dict]:
    """Fetch weather for all configured target cities."""
    return [get_weather(c["name"]) for c in TARGET_CITIES]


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
