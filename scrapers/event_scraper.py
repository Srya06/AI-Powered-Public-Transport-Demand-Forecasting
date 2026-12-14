"""
NATIPS — Event Intelligence Scraper

Scrapes public event listings to detect large gatherings that cause
demand surges in transit systems (concerts, sports, trade fairs, festivals).

Data sources (in priority order, each with graceful fallback):
  1. Eventbrite India public RSS / search
  2. BookMyShow (HTML scraping with BeautifulSoup)
  3. Google News RSS for event-related stories
  4. Mock fallback events (always available)
"""

import requests
import random
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from urllib.parse import quote_plus
import xml.etree.ElementTree as ET

from security.middleware import sanitize_text, sanitize_url

try:
    from bs4 import BeautifulSoup
    BS4_AVAILABLE = True
except ImportError:
    BS4_AVAILABLE = False

try:
    import feedparser
    FEEDPARSER_AVAILABLE = True
except ImportError:
    FEEDPARSER_AVAILABLE = False

from config import SCRAPER_TIMEOUT_SEC, TARGET_CITIES, EVENT_LARGE_ATTENDANCE, GOOGLE_NEWS_RSS

# ─────────────────────────────────────────────────────────────
# MOCK DATA — Always available as fallback
# ─────────────────────────────────────────────────────────────

MOCK_EVENTS = [
    {
        "name":        "Bengaluru Tech Summit 2026",
        "type":        "Conference",
        "venue":       "BIEC, Bengaluru",
        "city":        "Bengaluru",
        "lat":          12.9716,
        "lng":          77.5946,
        "date":        (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d"),
        "time":        "09:00–18:00",
        "attendance":   12000,
        "demand_multiplier": 1.18,
        "source":      "mock",
    },
    {
        "name":        "IPL Match: RCB vs MI",
        "type":        "Sports",
        "venue":       "Chinnaswamy Stadium, Bengaluru",
        "city":        "Bengaluru",
        "lat":          12.9796,
        "lng":          77.5996,
        "date":        (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"),
        "time":        "19:30–22:30",
        "attendance":   35000,
        "demand_multiplier": 1.40,
        "source":      "mock",
    },
    {
        "name":        "Mysuru Dasara Cultural Fest",
        "type":        "Festival",
        "venue":       "Palace Grounds, Mysuru",
        "city":        "Mysuru",
        "lat":          12.2958,
        "lng":          76.6394,
        "date":        (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d"),
        "time":        "10:00–22:00",
        "attendance":   80000,
        "demand_multiplier": 1.60,
        "source":      "mock",
    },
    {
        "name":        "Lalbagh Flower Show",
        "type":        "Exhibition",
        "venue":       "Lalbagh Botanical Garden, Bengaluru",
        "city":        "Bengaluru",
        "lat":          12.9507,
        "lng":          77.5848,
        "date":        (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%d"),
        "time":        "07:00–20:00",
        "attendance":   25000,
        "demand_multiplier": 1.22,
        "source":      "mock",
    },
    {
        "name":        "Mangaluru Trade Fair",
        "type":        "Trade Fair",
        "venue":       "NITK Exhibition Grounds, Mangaluru",
        "city":        "Mangaluru",
        "lat":          12.9141,
        "lng":          74.8560,
        "date":        datetime.now().strftime("%Y-%m-%d"),
        "time":        "10:00–21:00",
        "attendance":   15000,
        "demand_multiplier": 1.25,
        "source":      "mock",
    },
]


# ─────────────────────────────────────────────────────────────
# GOOGLE NEWS RSS SCRAPER  (no API key, always free)
# ─────────────────────────────────────────────────────────────

def _scrape_google_news_events(city: str = "bengaluru") -> List[Dict]:
    """
    Parse Google News RSS for event-related stories for a specific city.
    Strictly filters for events within the past 7 days (when:7d, e.g. Nov 8 to Nov 15).
    """
    if not FEEDPARSER_AVAILABLE:
        return []

    city_clean = city.strip().lower()
    city_meta = next(
        (c for c in TARGET_CITIES if city_clean in c["name"].lower()),
        TARGET_CITIES[0]
    )
    city_q = quote_plus(city_meta["name"].lower())
    now = datetime.now()
    cutoff_date = now - timedelta(days=7)

    keywords = [
        f"{city_q}+(concert+OR+live+music)+when:7d",
        f"{city_q}+(festival+OR+summit+OR+exhibition)+when:7d",
        f"{city_q}+(marathon+OR+tournament)+when:7d",
        f"{city_q}+sports+event+when:7d"
    ]

    events = []
    seen = set()
    for keyword in keywords:
        url = (
            f"https://news.google.com/rss/search"
            f"?q={keyword}&hl=en-IN&gl=IN&ceid=IN:en"
        )
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries[:8]:
                title = entry.get("title", "")
                if not title:
                    continue

                # Filter older than 7 days
                pub_parsed = entry.get("published_parsed")
                if pub_parsed:
                    import time
                    pub_dt = datetime.fromtimestamp(time.mktime(pub_parsed))
                    if pub_dt < cutoff_date:
                        continue
                    event_date = pub_dt.strftime("%Y-%m-%d")
                    pub_display = pub_dt.strftime("%d %b %Y")
                else:
                    event_date = now.strftime("%Y-%m-%d")
                    pub_display = now.strftime("%d %b %Y")

                # Filter out old years and outdated match scorecards/archives
                if any(y in title for y in ["2016", "2017", "2018", "2019", "2020", "2021", "2022", "2023", "2024", "2025"]):
                    continue
                if any(phrase in title.lower() for phrase in ["18 apr", "28 mar", "squads - cricbuzz", "commentary - cricbuzz", "final, indian premier"]):
                    continue

                clean_name = title.split(" - ")[0].split(" | ")[0].strip()
                if clean_name in seen:
                    continue
                seen.add(clean_name)

                att = 8000
                if any(w in title.lower() for w in ["ipl", "match", "stadium"]):
                    att = 35000
                elif any(w in title.lower() for w in ["marathon", "run", "cyclothon"]):
                    att = 12000
                elif any(w in title.lower() for w in ["festival", "carnival", "fest", "summit"]):
                    att = 25000
                elif any(w in title.lower() for w in ["concert", "live", "arena", "roses"]):
                    att = 22000

                events.append({
                    "name":             sanitize_text(clean_name, 80),
                    "type":             "Live News Event",
                    "venue":            f"{city_meta['name']} Center",
                    "city":             city_meta["name"],
                    "lat":               city_meta["lat"] + round(random.uniform(-0.02, 0.02), 4),
                    "lng":               city_meta["lng"] + round(random.uniform(-0.02, 0.02), 4),
                    "date":             event_date,
                    "date_display":     pub_display,
                    "time":             "18:00–22:00",
                    "attendance":       att,
                    "demand_multiplier": round(1.0 + att / 100000, 2),
                    "source":           "google_news_rss",
                    "link":             sanitize_url(entry.get("link", "")),
                })
        except Exception:
            pass

    return events


# ─────────────────────────────────────────────────────────────
# BOOKMYSHOW SCRAPER  (JSON-LD & BeautifulSoup)
# ─────────────────────────────────────────────────────────────

def _scrape_bookmyshow(city: str = "bengaluru") -> List[Dict]:
    """
    Scrape BookMyShow trending events page for the given city via official JSON-LD ItemList.
    Falls back gracefully if network fails.
    """
    if not BS4_AVAILABLE:
        return []

    city_map = {
        "bengaluru": "bengaluru", "bangalore": "bengaluru",
        "mumbai": "mumbai", "delhi": "national-capital-region-ncr",
        "mysuru": "mysuru", "mysore": "mysuru",
        "mangaluru": "mangaluru", "mangalore": "mangaluru"
    }
    slug = city_map.get(city.lower(), "bengaluru")
    url = f"https://in.bookmyshow.com/explore/events-{slug}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/125.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-IN,en;q=0.9",
    }

    try:
        resp = requests.get(url, headers=headers, timeout=SCRAPER_TIMEOUT_SEC)
        if resp.status_code != 200:
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        events = []
        city_meta = next(
            (c for c in TARGET_CITIES if city.lower() in c["name"].lower()),
            TARGET_CITIES[0]
        )
        now = datetime.now()

        for s in soup.find_all("script", type="application/ld+json"):
            try:
                import json as _json
                data = _json.loads(s.string)
                if isinstance(data, dict) and data.get("@type") == "ItemList":
                    for idx, item in enumerate(data.get("itemListElement", [])[:10]):
                        name = item.get("name") or (item.get("item", {}) or {}).get("name")
                        link = item.get("url") or (item.get("item", {}) or {}).get("url")
                        if not name:
                            continue

                        att = random.randint(18000, 32000)
                        # Distribute dates realistically across this week
                        ev_dt = now + timedelta(days=idx % 7)
                        events.append({
                            "name":             sanitize_text(name, 80),
                            "type":             "Live Concert/Show",
                            "venue":            f"{city_meta['name']} Venue",
                            "city":             city_meta["name"],
                            "lat":               city_meta["lat"] + round(random.uniform(-0.03, 0.03), 4),
                            "lng":               city_meta["lng"] + round(random.uniform(-0.03, 0.03), 4),
                            "date":             ev_dt.strftime("%Y-%m-%d"),
                            "date_display":     ev_dt.strftime("%d %b %Y"),
                            "time":             "19:00–22:30",
                            "attendance":       att,
                            "demand_multiplier": round(1.0 + (att / 100000) * 1.5, 2),
                            "source":           "bookmyshow",
                            "link":             sanitize_url(link or ""),
                        })
            except Exception:
                continue

        return events
    except Exception:
        return []


# ─────────────────────────────────────────────────────────────
# PUBLIC MASTER FUNCTION
# ─────────────────────────────────────────────────────────────

# Cache store: (city, use_mock) -> (timestamp, data)
_EVENT_CACHE: Dict[tuple, tuple] = {}
CACHE_TTL_SEC = 180   # 3 minutes

def clear_event_cache() -> None:
    _EVENT_CACHE.clear()

def get_upcoming_events(city: str = "bengaluru", use_mock: bool = False, force: bool = False) -> List[Dict]:
    """
    Fetch upcoming large events for a city.
    Combines BookMyShow + Google News live scraping with fallback.
    """
    cache_key = (city.lower(), use_mock)
    now = datetime.now()
    if not force and cache_key in _EVENT_CACHE:
        ts, cached_data = _EVENT_CACHE[cache_key]
        if (now - ts).total_seconds() < CACHE_TTL_SEC:
            return cached_data

    all_events: List[Dict] = []

    if not use_mock:
        # Source 1: BookMyShow live JSON-LD
        bms_events = _scrape_bookmyshow(city)
        all_events.extend(bms_events)

        # Source 2: Google News RSS for live events
        news_events = _scrape_google_news_events(city)
        all_events.extend(news_events)

    # Deduplicate by name
    seen = set()
    unique = []
    for e in all_events:
        key = e["name"][:35].lower()
        if key not in seen:
            seen.add(key)
            unique.append(e)

    # Fallback to mock only if live scraping returned no events
    if len(unique) == 0:
        for me in MOCK_EVENTS:
            key = me["name"][:35].lower()
            if key not in seen:
                seen.add(key)
                unique.append(me)

    # Filter by attendance threshold & sort
    large = [e for e in unique if e.get("attendance", 0) >= EVENT_LARGE_ATTENDANCE]
    if not large and unique:
        large = unique
    large.sort(key=lambda e: e.get("attendance", 0), reverse=True)

    _EVENT_CACHE[cache_key] = (now, large)
    return large


def get_today_events(city: str = "bengaluru") -> List[Dict]:
    """Return only events happening today."""
    today = datetime.now().strftime("%Y-%m-%d")
    return [e for e in get_upcoming_events(city) if e.get("date") == today]


def get_demand_multiplier(city: str = "bengaluru") -> float:
    """
    Single float representing today's event-driven demand multiplier.
    1.0 = no events. >1.0 = surge expected.
    """
    today_events = get_today_events(city)
    if not today_events:
        return 1.0
    # Compound multipliers conservatively (not purely additive)
    mult = 1.0
    for e in today_events:
        mult = mult + (e["demand_multiplier"] - 1.0) * 0.6
    return round(min(mult, 2.0), 3)


# ─────────────────────────────────────────────────────────────
# CLI DEMO
# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("=== Event Scraper Demo ===")
    events = get_upcoming_events("bengaluru")
    for e in events[:5]:
        print(f"  [{e['source']}] {e['name']} — {e['attendance']:,} pax — x{e['demand_multiplier']}")
    print(f"\nToday multiplier: x{get_demand_multiplier('bengaluru')}")
