"""
NATIPS — GTFS-Realtime Vehicle Position Integration

Fetches live vehicle (bus/train) GPS coordinates from GTFS-RT feeds.
Simulates realistic vehicle movement when live feeds are unavailable.

GTFS-RT spec: https://developers.google.com/transit/gtfs-realtime
"""

import math
import random
import time
from typing import List, Dict, Optional
from datetime import datetime

try:
    from google.transit import gtfs_realtime_pb2
    import requests
    GTFS_RT_AVAILABLE = True
except ImportError:
    GTFS_RT_AVAILABLE = False

from config import GTFS_RT_URL, GTFS_RT_ENABLED, SCRAPER_TIMEOUT_SEC, TARGET_CITIES, WS_VEHICLES_PER_CITY

# ─────────────────────────────────────────────────────────────
# CITY ROUTE CORRIDORS
# Realistic bus/metro route corridors for major Indian cities.
# Each corridor is a list of (lat, lng) waypoints.
# ─────────────────────────────────────────────────────────────

CORRIDORS = {
    "Bengaluru": [
        # Metro Green Line: Nagasandra → Yelachenahalli
        [(13.0350,77.5190),(12.9716,77.5946),(12.9177,77.6259),(12.9107,77.6433)],
        # Metro Purple Line: Baiyappanahalli → Whitefield
        [(12.9960,77.6429),(12.9716,77.5946),(12.9500,77.5300),(12.9300,77.4700)],
        # Bus: Majestic → Electronic City
        [(12.9767,77.5713),(12.9500,77.5800),(12.8993,77.6274),(12.8440,77.6600)],
    ],
    "Delhi": [
        [(28.6139,77.2090),(28.6448,77.1957),(28.7041,77.1025),(28.7500,77.0900)],
        [(28.5672,77.3219),(28.6139,77.2090),(28.5800,77.1600),(28.5100,77.1000)],
    ],
    "Mumbai": [
        [(19.0760,72.8777),(19.1200,72.9000),(19.1800,72.9300),(19.2300,72.8600)],
    ],
    "Mysuru": [
        [(12.2958,76.6394),(12.3100,76.6500),(12.3300,76.6600)],
    ],
}

# Vehicle types per city
VEHICLE_TYPES = {
    "Bengaluru": ["Metro", "Metro", "BMTC Bus", "BMTC Bus", "BMTC Bus"],
    "Delhi":     ["Metro", "Metro", "DTC Bus",  "DTC Bus"],
    "Mumbai":    ["Metro", "BEST Bus", "BEST Bus"],
    "Mysuru":    ["KSRTC Bus", "KSRTC Bus"],
}

# ─────────────────────────────────────────────────────────────
# SIMULATED VEHICLE STATE
# Each vehicle has a persistent position that moves along a corridor
# ─────────────────────────────────────────────────────────────

class _VehicleState:
    def __init__(self, vehicle_id: str, city: str, vtype: str, corridor: List):
        self.vehicle_id = vehicle_id
        self.city       = city
        self.vtype      = vtype
        self.corridor   = corridor
        # Start at a random waypoint
        self.seg_idx    = random.randint(0, max(len(corridor) - 2, 0))
        self.progress   = random.random()    # 0.0 → 1.0 along current segment
        self.speed_kmh  = 25 + random.uniform(-10, 15)
        self.direction  = random.choice(["forward", "backward"])
        self._last_tick = time.time()

    def step(self):
        """Advance vehicle position by simulating elapsed time."""
        now        = time.time()
        dt_hours   = (now - self._last_tick) / 3600
        self._last_tick = now

        # Distance covered (in degrees lat/lng ≈ 111 km each)
        dist_deg   = self.speed_kmh * dt_hours / 111.0

        seg_len    = self._segment_length()
        if seg_len < 1e-9:
            seg_len = 0.001

        self.progress += dist_deg / seg_len

        if self.progress >= 1.0:
            self.progress = 0.0
            if self.direction == "forward":
                self.seg_idx += 1
                if self.seg_idx >= len(self.corridor) - 1:
                    self.seg_idx = max(len(self.corridor) - 2, 0)
                    self.direction = "backward"
            else:
                self.seg_idx -= 1
                if self.seg_idx < 0:
                    self.seg_idx = 0
                    self.direction = "forward"

        # Add tiny jitter for realism
        self.speed_kmh = max(5, min(80, self.speed_kmh + random.uniform(-2, 2)))

    def _segment_length(self) -> float:
        if self.seg_idx >= len(self.corridor) - 1:
            return 0.001
        a = self.corridor[self.seg_idx]
        b = self.corridor[self.seg_idx + 1]
        return math.sqrt((b[0]-a[0])**2 + (b[1]-a[1])**2)

    def position(self) -> Dict:
        self.step()
        if self.seg_idx >= len(self.corridor) - 1:
            lat, lng = self.corridor[-1]
        else:
            a = self.corridor[self.seg_idx]
            b = self.corridor[self.seg_idx + 1]
            t = self.progress
            lat = a[0] + t * (b[0] - a[0]) + random.uniform(-0.0003, 0.0003)
            lng = a[1] + t * (b[1] - a[1]) + random.uniform(-0.0003, 0.0003)

        return {
            "vehicle_id":   self.vehicle_id,
            "city":         self.city,
            "type":         self.vtype,
            "lat":          round(lat, 6),
            "lng":          round(lng, 6),
            "speed_kmh":    round(self.speed_kmh, 1),
            "heading":      round(random.uniform(0, 360)),
            "occupancy":    random.choice(["LOW", "MEDIUM", "HIGH", "FULL"]),
            "timestamp":    datetime.now().strftime("%H:%M:%S"),
            "status":       "RUNNING",
        }


# ─────────────────────────────────────────────────────────────
# FLEET SIMULATION POOL
# ─────────────────────────────────────────────────────────────

_vehicle_pool: List[_VehicleState] = []

def _init_vehicle_pool():
    global _vehicle_pool
    if _vehicle_pool:
        return

    vid = 1
    for city, corridors in CORRIDORS.items():
        vtypes = VEHICLE_TYPES.get(city, ["Bus"])
        for _ in range(WS_VEHICLES_PER_CITY):
            corridor = random.choice(corridors)
            vtype    = random.choice(vtypes)
            _vehicle_pool.append(
                _VehicleState(
                    vehicle_id=f"{city[:3].upper()}-{vid:04d}",
                    city=city,
                    vtype=vtype,
                    corridor=corridor,
                )
            )
            vid += 1

_init_vehicle_pool()


# ─────────────────────────────────────────────────────────────
# GTFS-RT LIVE PARSER
# ─────────────────────────────────────────────────────────────

def _fetch_live_positions() -> Optional[List[Dict]]:
    """
    Fetch real vehicle positions from a GTFS-RT feed.
    Returns None on failure so caller falls back to simulation.
    """
    if not (GTFS_RT_AVAILABLE and GTFS_RT_ENABLED and GTFS_RT_URL):
        return None

    try:
        resp = requests.get(GTFS_RT_URL, timeout=SCRAPER_TIMEOUT_SEC,
                            headers={"Accept": "application/x-protobuf"})
        if resp.status_code != 200:
            return None

        feed = gtfs_realtime_pb2.FeedMessage()
        feed.ParseFromString(resp.content)

        positions = []
        for entity in feed.entity[:50]:   # cap at 50 vehicles
            if not entity.HasField("vehicle"):
                continue
            vp   = entity.vehicle
            pos  = vp.position
            positions.append({
                "vehicle_id": entity.id,
                "city":       "Bengaluru",
                "type":       "Transit",
                "lat":        round(pos.latitude,  6),
                "lng":        round(pos.longitude, 6),
                "speed_kmh":  round(pos.speed * 3.6, 1) if pos.speed else 0,
                "heading":    round(pos.bearing) if pos.bearing else 0,
                "occupancy":  "UNKNOWN",
                "timestamp":  datetime.now().strftime("%H:%M:%S"),
                "status":     "RUNNING",
            })
        return positions if positions else None

    except Exception:
        return None


# ─────────────────────────────────────────────────────────────
# PUBLIC API
# ─────────────────────────────────────────────────────────────

def get_vehicle_positions(city: Optional[str] = None) -> List[Dict]:
    """
    Return current vehicle positions.
    Uses GTFS-RT live feed if enabled; otherwise uses smooth simulation.
    """
    live = _fetch_live_positions()
    if live:
        if city:
            return [v for v in live if v["city"] == city]
        return live

    # Simulated positions
    positions = [v.position() for v in _vehicle_pool]
    if city:
        positions = [p for p in positions if p["city"] == city]
    return positions


def get_fleet_summary() -> Dict:
    """Return a summary of all simulated vehicles across cities."""
    positions = get_vehicle_positions()
    by_city   = {}
    for p in positions:
        c = p["city"]
        if c not in by_city:
            by_city[c] = {"total": 0, "metro": 0, "bus": 0, "occupancy_high": 0}
        by_city[c]["total"] += 1
        if "Metro" in p["type"]:
            by_city[c]["metro"] += 1
        else:
            by_city[c]["bus"] += 1
        if p["occupancy"] in ("HIGH", "FULL"):
            by_city[c]["occupancy_high"] += 1

    return {
        "source":        "gtfs_rt" if (GTFS_RT_AVAILABLE and GTFS_RT_ENABLED) else "simulation",
        "total_vehicles": len(positions),
        "by_city":        by_city,
        "fetched_at":     datetime.now().strftime("%H:%M:%S IST"),
    }


# ─────────────────────────────────────────────────────────────
# CLI DEMO
# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("=== GTFS-RT Vehicle Positions Demo ===")
    positions = get_vehicle_positions()
    for p in positions[:6]:
        print(f"  {p['vehicle_id']} | {p['city']} | {p['type']} | "
              f"({p['lat']}, {p['lng']}) | {p['speed_kmh']} km/h | {p['occupancy']}")
    summary = get_fleet_summary()
    print(f"\nTotal vehicles: {summary['total_vehicles']} | Source: {summary['source']}")
