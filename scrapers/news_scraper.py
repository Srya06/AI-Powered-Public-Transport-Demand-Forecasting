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

# ─────────────────────────────────────────────────────────────
# KEYWORD RULES  (keyword → alert_level, category, demand_impact)
# ─────────────────────────────────────────────────────────────

ALERT_RULES = [
    # Critical disruptions
    {"keywords": ["bandh", "shutdown", "curfew"],           "level": "CRITICAL", "category": "STRIKE",    "demand_delta": -0.60},
    {"keywords": ["cyclone", "cyclonic", "flood warning"],  "level": "CRITICAL", "category": "WEATHER",   "demand_delta": -0.55},
    {"keywords": ["metro breakdown", "metro closed"],       "level": "CRITICAL", "category": "BREAKDOWN",  "demand_delta": -0.40},
    # High disruptions
    {"keywords": ["bus strike", "transport strike", "ksrtc strike", "bmtc strike"], "level": "HIGH", "category": "STRIKE", "demand_delta": -0.35},
    {"keywords": ["waterlogging", "heavy rain", "flooding"],  "level": "HIGH",   "category": "WEATHER",   "demand_delta": -0.20},
    {"keywords": ["road blocked", "road closure", "diversion"], "level": "HIGH",  "category": "ROAD",     "demand_delta": -0.10},
    {"keywords": ["fare hike", "fare increase"],              "level": "HIGH",   "category": "POLICY",    "demand_delta": +0.08},
    # Medium events
    {"keywords": ["metro expansion", "new metro line"],       "level": "MEDIUM", "category": "INFRA",     "demand_delta": +0.12},
    {"keywords": ["political rally", "election", "vote"],     "level": "MEDIUM", "category": "EVENT",     "demand_delta": +0.15},
    {"keywords": ["marathon", "cycling event"],               "level": "MEDIUM", "category": "EVENT",     "demand_delta": +0.10},
    # Low / Informational
    {"keywords": ["metro delay", "bus delay", "late"],        "level": "LOW",    "category": "DELAY",     "demand_delta": -0.05},
    {"keywords": ["new route", "frequency increase"],         "level": "LOW",    "category": "SERVICE",   "demand_delta": +0.05},
]

RSS_FEEDS = [
    # Google News RSS — public, no auth
    "https://news.google.com/rss/search?q=india+transport+strike+metro+bus&hl=en-IN&gl=IN&ceid=IN:en",
    "https://news.google.com/rss/search?q=bengaluru+metro+bus+bandh+flooding&hl=en-IN&gl=IN&ceid=IN:en",
    # Times of India Transport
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
        "timestamp":   datetime.now().strftime("%Y-%m-%d %H:%M"),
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
        "timestamp":   datetime.now().strftime("%Y-%m-%d %H:%M"),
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
        "timestamp":   datetime.now().strftime("%Y-%m-%d %H:%M"),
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
# RSS SCRAPER
# ─────────────────────────────────────────────────────────────

def _scrape_rss_feeds() -> List[Dict]:
    """Parse all configured RSS feeds and classify relevant articles."""
    if not FEEDPARSER_AVAILABLE:
        return []

    alerts = []
    seen_headlines = set()

    for feed_url in RSS_FEEDS:
        try:
            feed = feedparser.parse(feed_url)
            for entry in feed.entries[:8]:
                title = entry.get("title", "")
                if not title or title in seen_headlines:
                    continue
                seen_headlines.add(title)

                rule = classify_headline(title)
                if not rule:
                    continue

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
                    "headline":    title[:120],
                    "summary":     summary or "No summary available.",
                    "level":       rule["level"],
                    "category":    rule["category"],
                    "demand_delta": rule["demand_delta"],
                    "city":        city,
                    "timestamp":   entry.get("published", datetime.now().strftime("%Y-%m-%d %H:%M")),
                    "link":        entry.get("link", ""),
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

# Cache store: use_mock -> (timestamp, data)
_NEWS_CACHE: Dict[bool, tuple] = {
    True:  (datetime.now(), MOCK_ALERTS),
    False: (datetime.now(), MOCK_ALERTS)
}
CACHE_TTL_SEC = 300   # 5 minutes

def get_transit_alerts(use_mock: bool = True) -> List[Dict]:
    """
    Fetch live transit disruption alerts from RSS feeds.
    Falls back to mock alerts to ensure agents always have context. Uses 5-minute cache.
    """
    now = datetime.now()
    if use_mock in _NEWS_CACHE:
        ts, cached_data = _NEWS_CACHE[use_mock]
        if (now - ts).total_seconds() < CACHE_TTL_SEC:
            return cached_data

    level_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
    all_alerts = _scrape_rss_feeds()

    if use_mock or len(all_alerts) < 2:
        all_alerts = MOCK_ALERTS + all_alerts

    # Deduplicate
    seen = set()
    unique = []
    for a in all_alerts:
        key = a["headline"][:40].lower()
        if key not in seen:
            seen.add(key)
            unique.append(a)

    unique.sort(key=lambda a: level_order.get(a["level"], 4))
    _NEWS_CACHE[use_mock] = (now, unique)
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
