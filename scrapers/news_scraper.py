"""
NATIPS — News & Disruption Scraper

Monitors Indian transit news feeds for:
  - Strikes / Bandhs
  - Metro / Bus breakdowns
  - Flooding / Waterlogging
  - Road closures / VIP events
  - Fare hike announcements

Sources (all free, no API key required):
  1. Google News RSS — Indian transport keywords
  2. Times of India RSS (public transport section)
  3. NDTV RSS
  4. Mock fallback alerts
"""

import re
import random
from datetime import datetime, timedelta
from typing import List, Dict, Optional

try:
    import feedparser
    FEEDPARSER_AVAILABLE = True
except ImportError:
    FEEDPARSER_AVAILABLE = False

try:
    import requests
    from bs4 import BeautifulSoup
    BS4_AVAILABLE = True
except ImportError:
    BS4_AVAILABLE = False

from config import SCRAPER_TIMEOUT_SEC
from security.middleware import sanitize_text, sanitize_url

# ─────────────────────────────────────────────────────────────
# KEYWORD RULES  (keyword → alert_level, category, demand_impact)
# ─────────────────────────────────────────────────────────────

ALERT_RULES = [
    # Critical disruptions
    {"keywords": ["bandh", "shutdown", "curfew", "halt", "all-out strike", "blockade"], "level": "CRITICAL", "category": "STRIKE",    "demand_delta": -0.60},
    {"keywords": ["cyclone", "cyclonic", "flood warning", "submerged", "red alert", "cloudburst"],  "level": "CRITICAL", "category": "WEATHER",   "demand_delta": -0.55},
    {"keywords": ["metro breakdown", "metro closed", "derail", "track damage", "overhead wire"],       "level": "CRITICAL", "category": "BREAKDOWN",  "demand_delta": -0.40},
    # High disruptions
    {"keywords": ["strike", "bus strike", "transport strike", "ksrtc strike", "bmtc strike", "dtc strike", "best strike", "chakka jam", "rasta roko", "protest", "cab strike", "auto strike"], "level": "HIGH", "category": "STRIKE", "demand_delta": -0.35},
    {"keywords": ["waterlogging", "heavy rain", "flooding", "waterlogged", "inundated", "rain havoc", "downpour", "thunderstorm"],  "level": "HIGH",   "category": "WEATHER",   "demand_delta": -0.20},
    {"keywords": ["road blocked", "road closure", "diversion", "traffic jam", "congestion", "gridlock", "flyover repair", "traffic advisory", "choke"], "level": "HIGH",  "category": "ROAD",     "demand_delta": -0.10},
    {"keywords": ["fare hike", "fare revision", "ticket price", "fare increase", "fares revised", "smart card"], "level": "HIGH",   "category": "POLICY",    "demand_delta": +0.08},
    # Medium events
    {"keywords": ["metro expansion", "new metro line", "metro station", "metro corridor", "trial run", "pink line", "purple line", "yellow line"], "level": "MEDIUM", "category": "INFRA",     "demand_delta": +0.12},
    {"keywords": ["political rally", "election", "vote", "procession", "vip movement", "summit", "modi visit"], "level": "MEDIUM", "category": "EVENT",     "demand_delta": +0.15},
    {"keywords": ["marathon", "cycling event", "cyclothon", "ipl match", "cricket match", "stadium"], "level": "MEDIUM", "category": "EVENT",     "demand_delta": +0.10},
    # Low / Informational
    {"keywords": ["metro delay", "bus delay", "late", "delayed", "slow", "crowd", "rush", "technical snag"], "level": "LOW",    "category": "DELAY",     "demand_delta": -0.05},
    {"keywords": ["new route", "frequency increase", "extra buses", "special buses", "feeder bus", "extra trips", "air-conditioned bus"], "level": "LOW", "category": "SERVICE",   "demand_delta": +0.05},
]

RSS_FEEDS = [
    # Google News RSS — strictly last 7 days (when:7d)
    "https://news.google.com/rss/search?q=bengaluru+(metro+OR+bmtc+OR+traffic+OR+strike+OR+rain)+when:7d&hl=en-IN&gl=IN&ceid=IN:en",
    "https://news.google.com/rss/search?q=delhi+(metro+OR+dtc+OR+traffic+OR+strike)+when:7d&hl=en-IN&gl=IN&ceid=IN:en",
    "https://news.google.com/rss/search?q=mumbai+(local+train+OR+best+bus+OR+traffic)+when:7d&hl=en-IN&gl=IN&ceid=IN:en",
    "https://news.google.com/rss/search?q=india+(public+transport+OR+railway+OR+metro+strike)+when:7d&hl=en-IN&gl=IN&ceid=IN:en",
    # Times of India Transport section
    "https://timesofindia.indiatimes.com/topic/public-transport/feeds",
]

MOCK_ALERTS = [
    {
        "headline":    "BMTC announces 10% fare revision for urban routes",
        "summary":     "BMTC has announced a fare revision effective next Monday. Commuters expected to shift to transit.",
        "level":       "HIGH",
        "category":    "POLICY",
        "demand_delta": +0.08,
        "city":        "Bengaluru",
        "timestamp":   datetime.now().strftime("%d %b %Y, %I:%M %p"),
        "source":      "mock",
        "actionable":  "Increase fleet capacity to handle expected ridership surge.",
    },
    {
        "headline":    "Namma Metro Green Line frequency increased to 3 minutes",
        "summary":     "BMRCL increases frequency during peak hours on Green Line due to high passenger load.",
        "level":       "MEDIUM",
        "category":    "SERVICE",
        "demand_delta": +0.12,
        "city":        "Bengaluru",
        "timestamp":   (datetime.now() - timedelta(days=1)).strftime("%d %b %Y, %I:%M %p"),
        "source":      "mock",
        "actionable":  "Ensure adequate platform staff at Majestic and KR Puram interchange.",
    },
    {
        "headline":    "IMD issues Yellow Alert for heavy rain in Bengaluru",
        "summary":     "IMD forecasts heavy to very heavy rainfall in Bengaluru from Thursday. Waterlogging expected in low-lying areas.",
        "level":       "HIGH",
        "category":    "WEATHER",
        "demand_delta": -0.18,
        "city":        "Bengaluru",
        "timestamp":   (datetime.now() - timedelta(days=2)).strftime("%d %b %Y, %I:%M %p"),
        "source":      "mock",
        "actionable":  "Pre-position rescue buses. Alert drivers about high-risk flood routes.",
    },
]


# ─────────────────────────────────────────────────────────────
# CLASSIFIER — Apply keyword rules to headline text
# ─────────────────────────────────────────────────────────────

def classify_headline(text: str) -> Optional[Dict]:
    """Match a headline against alert rules. Returns the first matching rule or None."""
    text_lower = text.lower()
    for rule in ALERT_RULES:
        if any(kw in text_lower for kw in rule["keywords"]):
            return rule
    return None


# ─────────────────────────────────────────────────────────────
# RSS SCRAPER (Strictly last 7 days: Nov 8 to Nov 15, 2026)
# ─────────────────────────────────────────────────────────────

def _scrape_rss_feeds() -> List[Dict]:
    """Parse all configured RSS feeds and classify relevant articles from the last 7 days."""
    if not FEEDPARSER_AVAILABLE:
        return []

    alerts = []
    seen_headlines = set()
    now = datetime.now()
    cutoff_date = now - timedelta(days=7)  # Strictly last 7 days

    for feed_url in RSS_FEEDS:
        try:
            feed = feedparser.parse(feed_url)
            for entry in feed.entries[:12]:
                title = entry.get("title", "")
                if not title or title in seen_headlines:
                    continue

                # Filter out articles older than 7 days
                pub_parsed = entry.get("published_parsed")
                if pub_parsed:
                    import time
                    pub_dt = datetime.fromtimestamp(time.mktime(pub_parsed))
                    if pub_dt < cutoff_date:
                        continue
                    pub_str = pub_dt.strftime("%d %b %Y, %I:%M %p")
                else:
                    pub_str = now.strftime("%d %b %Y, %I:%M %p")

                # Filter out old years and historical replays
                if any(y in title for y in ["2016", "2017", "2018", "2019", "2020", "2021", "2022", "2023", "2024", "2025"]):
                    continue

                rule = classify_headline(title)
                if not rule:
                    continue

                seen_headlines.add(title)

                summary = (
                    entry.get("summary", "") or
                    entry.get("description", "")
                )
                # Strip HTML tags from summary
                summary = re.sub(r"<[^>]+>", "", summary).strip()[:200]

                # Try to detect city from headline
                city = "Bengaluru"
                for c in ["Delhi", "Mumbai", "Chennai", "Hyderabad", "Mysuru", "Bengaluru", "Bangalore"]:
                    if c.lower() in title.lower():
                        city = "Bengaluru" if c == "Bangalore" else c
                        break

                alerts.append({
                    "headline":    sanitize_text(title, 120),
                    "summary":     sanitize_text(summary, 280) or "No summary available.",
                    "level":       rule["level"],
                    "category":    rule["category"],
                    "demand_delta": rule["demand_delta"],
                    "city":        city,
                    "timestamp":   pub_str,
                    "link":        sanitize_url(entry.get("link", "")),
                    "source":      "rss",
                    "actionable":  _get_action(rule["category"], rule["demand_delta"]),
                })
        except Exception:
            continue

    return alerts


def _get_action(category: str, demand_delta: float) -> str:
    """Generate a short operational action recommendation."""
    actions = {
        "STRIKE":    "Activate reserve fleet. Issue passenger advisory.",
        "WEATHER":   "Alert drivers to high-risk flood routes. Pre-position buses.",
        "BREAKDOWN": "Reroute affected passengers via bus bridges.",
        "ROAD":      "Update route diversions. Notify drivers via dispatch.",
        "POLICY":    "Brief station staff on new fare structure.",
        "INFRA":     "Update transit maps and passenger information systems.",
        "EVENT":     "Increase frequency on corridors serving event venues.",
        "DELAY":     "Issue real-time updates via passenger app.",
        "SERVICE":   "Communicate new service changes to commuters.",
    }
    return actions.get(category, "Monitor and update operations team.")


# ─────────────────────────────────────────────────────────────
# PUBLIC FUNCTIONS
# ─────────────────────────────────────────────────────────────

# Cache store: cache_key -> (timestamp, data)
_NEWS_CACHE: Dict[str, tuple] = {}
CACHE_TTL_SEC = 180   # 3 minutes

def clear_news_cache() -> None:
    _NEWS_CACHE.clear()

def get_transit_alerts(use_mock: bool = False, force: bool = False) -> List[Dict]:
    """
    Fetch live transit disruption alerts from real-time RSS feeds.
    Falls back to mock alerts only if live scraping yields no results or is explicitly requested.
    """
    now = datetime.now()
    cache_key = f"mock_{use_mock}"
    if not force and cache_key in _NEWS_CACHE:
        ts, cached_data = _NEWS_CACHE[cache_key]
        if (now - ts).total_seconds() < CACHE_TTL_SEC:
            return cached_data

    level_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
    all_alerts = _scrape_rss_feeds() if not use_mock else []

    # If live scraping succeeded, use live alerts!
    if all_alerts:
        # Tag each as live
        for a in all_alerts:
            a["source"] = "rss"
    else:
        # Fall back to mock alerts if live scraping found nothing (e.g. offline)
        all_alerts = list(MOCK_ALERTS)

    # Deduplicate
    seen = set()
    unique = []
    for a in all_alerts:
        key = a["headline"][:40].lower()
        if key not in seen:
            seen.add(key)
            unique.append(a)

    unique.sort(key=lambda a: level_order.get(a["level"], 4))
    _NEWS_CACHE[cache_key] = (now, unique)
    return unique


def get_demand_adjustment(city: str = "Bengaluru") -> float:
    """
    Composite demand adjustment factor from news alerts for a city.
    Returns a float representing % change (e.g. -0.18 = demand down 18%).
    """
    alerts = get_transit_alerts()
    relevant = [a for a in alerts if city.lower() in a["city"].lower()]
    if not relevant:
        return 0.0

    # Take the strongest single signal (don't compound CRITICAL + STRIKE)
    strongest = sorted(relevant, key=lambda a: abs(a["demand_delta"]), reverse=True)
    return strongest[0]["demand_delta"]


def get_alert_level(city: str = "Bengaluru") -> str:
    """Get the highest alert level for a given city."""
    levels = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
    alerts = get_transit_alerts()
    relevant = [a for a in alerts if city.lower() in a["city"].lower()]
    if not relevant:
        return "NORMAL"
    return sorted(relevant, key=lambda a: levels.get(a["level"], 4))[0]["level"]


# ─────────────────────────────────────────────────────────────
# CLI DEMO
# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("=== News Scraper Demo ===")
    alerts = get_transit_alerts()
    for a in alerts[:5]:
        print(f"  [{a['level']}] [{a['category']}] {a['headline'][:70]}")
        print(f"    → {a['actionable']}")
    print(f"\nDemand adjustment for Bengaluru: {get_demand_adjustment('Bengaluru'):+.0%}")
    print(f"Alert level: {get_alert_level('Bengaluru')}")
