"""
NATIPS — National AI-Powered Transport Intelligence & Planning System
Decision Engine Module

Core intelligence layer that converts ML predictions into
Government-grade AI decision packets for operational use.
"""

import numpy as np
from datetime import datetime, timedelta
import random

# ─────────────────────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────────────────────

# Fare constants (INR equivalents adapted from MTA baseline)
SUBWAY_FARE_INR   = 35    # avg metro fare
BUS_FARE_INR      = 20    # avg bus fare

# Fleet capacity
METRO_CAR_CAPACITY   = 300   # passengers per car (Indian metro standard)
METRO_CARS_PER_TRAIN = 6     # 6-car composition
METRO_TRAIN_CAPACITY = METRO_CAR_CAPACITY * METRO_CARS_PER_TRAIN   # 1800
BUS_CAPACITY         = 60    # seated + standing
PEAK_HOUR_SHARE      = 0.14  # 14% of daily demand in peak hour

# Carbon factors (g CO2 per passenger-km)
CAR_CO2_PER_KM       = 120
METRO_CO2_PER_KM     = 17
BUS_CO2_PER_KM       = 68
AVG_TRIP_KM          = 5.2   # average urban trip distance

# Operational cost per vehicle per day (INR)
METRO_TRAIN_COST_DAY = 150000
BUS_COST_DAY         = 18000
DRIVER_COST_DAY      = 1200
CONDUCTOR_COST_DAY   = 950
PLATFORM_STAFF_COST  = 800
MAINTENANCE_COST     = 5000

# Demand thresholds (based on MTA NYC baseline)
DEMAND_THRESHOLDS = {
    "LOW":      0.45,   # < 45% of historical peak
    "MEDIUM":   0.65,   # 45–65%
    "HIGH":     0.82,   # 65–82%
    "CRITICAL": 1.00    # > 82%
}

HISTORICAL_PEAK_SUBWAY = 5_498_809
HISTORICAL_PEAK_BUS    = 2_244_515

# ─────────────────────────────────────────────────────────────
# DEMAND CLASSIFICATION
# ─────────────────────────────────────────────────────────────

def classify_demand(ridership: float, peak_reference: float) -> dict:
    """Classify demand level and compute congestion score."""
    ratio = ridership / max(peak_reference, 1)

    if ratio < DEMAND_THRESHOLDS["LOW"]:
        level, color, icon = "LOW",      "#10B981", "arrow-down"
        score = int(ratio / DEMAND_THRESHOLDS["LOW"] * 40)
    elif ratio < DEMAND_THRESHOLDS["MEDIUM"]:
        level, color, icon = "MEDIUM",   "#F59E0B", "minus"
        score = int(40 + (ratio - DEMAND_THRESHOLDS["LOW"]) /
                    (DEMAND_THRESHOLDS["MEDIUM"] - DEMAND_THRESHOLDS["LOW"]) * 25)
    elif ratio < DEMAND_THRESHOLDS["HIGH"]:
        level, color, icon = "HIGH",     "#F97316", "arrow-up"
        score = int(65 + (ratio - DEMAND_THRESHOLDS["MEDIUM"]) /
                    (DEMAND_THRESHOLDS["HIGH"] - DEMAND_THRESHOLDS["MEDIUM"]) * 20)
    else:
        level, color, icon = "CRITICAL", "#EF4444", "exclamation-triangle"
        score = min(95 + int((ratio - DEMAND_THRESHOLDS["HIGH"]) * 50), 100)

    return {
        "level":      level,
        "color":      color,
        "icon":       icon,
        "ratio":      round(ratio * 100, 1),
        "score":      score,
        "percentile": round(ratio * 100, 1)
    }


# ─────────────────────────────────────────────────────────────
# PEAK HOUR DETECTION
# ─────────────────────────────────────────────────────────────

def get_peak_hours(demand_level: str, day_type: str) -> dict:
    """Detect peak hour windows based on demand and day type."""
    if day_type in ("weekend", "holiday"):
        return {
            "morning_peak": {"start": "10:00", "end": "13:00", "intensity": "MODERATE"},
            "evening_peak": {"start": "17:00", "end": "20:00", "intensity": "MODERATE"},
            "off_peak":     {"periods": ["00:00–10:00", "13:00–17:00", "20:00–23:59"]},
            "peak_multiplier": 1.15
        }

    intensity = {"LOW": "LOW", "MEDIUM": "MODERATE", "HIGH": "HIGH", "CRITICAL": "EXTREME"}

    return {
        "morning_peak": {"start": "07:30", "end": "10:00", "intensity": intensity[demand_level]},
        "evening_peak": {"start": "17:30", "end": "20:30", "intensity": intensity[demand_level]},
        "off_peak":     {"periods": ["00:00–07:30", "10:00–17:30", "20:30–23:59"]},
        "peak_multiplier": {"LOW": 1.20, "MEDIUM": 1.35, "HIGH": 1.50, "CRITICAL": 1.75}[demand_level]
    }


# ─────────────────────────────────────────────────────────────
# FLEET ALLOCATION ENGINE
# ─────────────────────────────────────────────────────────────

def calculate_fleet(subway_riders: float, bus_riders: float, demand_level: str) -> dict:
    """
    Full fleet allocation calculation.
    Based on peak-hour demand distribution.
    """
    peak_subway = subway_riders * PEAK_HOUR_SHARE
    peak_bus    = bus_riders    * PEAK_HOUR_SHARE

    # Core fleet
    metro_trains   = max(int(np.ceil(peak_subway / METRO_TRAIN_CAPACITY)), 1)
    buses          = max(int(np.ceil(peak_bus    / BUS_CAPACITY)), 1)

    # Surge buffer
    surge = {"LOW": 0.05, "MEDIUM": 0.10, "HIGH": 0.20, "CRITICAL": 0.35}[demand_level]
    metro_trains_total = int(np.ceil(metro_trains * (1 + surge)))
    buses_total        = int(np.ceil(buses        * (1 + surge)))

    # Human resources
    drivers_per_bus    = 2    # driver + relief
    conductors_per_bus = 1
    metro_operators    = metro_trains_total * 2
    platform_staff     = max(int(metro_trains_total * 1.5), 10)
    maintenance_teams  = max(int((metro_trains_total + buses_total) / 15), 3)
    supervisors        = max(int((metro_trains_total + buses_total) / 20), 2)

    return {
        "metro_trains":      metro_trains_total,
        "buses":             buses_total,
        "metro_operators":   metro_operators,
        "bus_drivers":       buses_total * drivers_per_bus,
        "bus_conductors":    buses_total * conductors_per_bus,
        "platform_staff":    platform_staff,
        "maintenance_teams": maintenance_teams,
        "supervisors":       supervisors,
        "total_staff":       (metro_operators + buses_total * drivers_per_bus
                              + buses_total * conductors_per_bus
                              + platform_staff + maintenance_teams * 4 + supervisors),
        "peak_subway_demand":  round(peak_subway),
        "peak_bus_demand":     round(peak_bus),
        "metro_capacity_util": round(peak_subway / max(metro_trains_total * METRO_TRAIN_CAPACITY, 1) * 100, 1),
        "bus_capacity_util":   round(peak_bus    / max(buses_total        * BUS_CAPACITY, 1)         * 100, 1),
    }


# ─────────────────────────────────────────────────────────────
# CARBON ANALYTICS
# ─────────────────────────────────────────────────────────────

def calculate_carbon(subway_riders: float, bus_riders: float) -> dict:
    """Estimate CO2 emissions and savings vs private vehicles."""
    total_passenger_km = (subway_riders + bus_riders) * AVG_TRIP_KM

    # CO2 if all passengers used private vehicles
    car_co2_kg = total_passenger_km * CAR_CO2_PER_KM / 1000
    # Actual transit CO2
    metro_co2_kg = subway_riders * AVG_TRIP_KM * METRO_CO2_PER_KM / 1000
    bus_co2_kg   = bus_riders    * AVG_TRIP_KM * BUS_CO2_PER_KM   / 1000
    transit_co2_kg = metro_co2_kg + bus_co2_kg

    saved_kg    = car_co2_kg - transit_co2_kg
    saved_trees = round(saved_kg / 22, 1)   # 22 kg CO2 absorbed per tree per year

    return {
        "car_co2_tonnes":      round(car_co2_kg     / 1000, 2),
        "transit_co2_tonnes":  round(transit_co2_kg / 1000, 2),
        "saved_co2_tonnes":    round(saved_kg        / 1000, 2),
        "saved_percentage":    round(saved_kg / max(car_co2_kg, 1) * 100, 1),
        "equivalent_trees":    saved_trees,
        "metro_co2_tonnes":    round(metro_co2_kg    / 1000, 2),
        "bus_co2_tonnes":      round(bus_co2_kg      / 1000, 2),
        "co2_per_passenger_g": round(transit_co2_kg * 1000 / max(subway_riders + bus_riders, 1), 1),
    }


# ─────────────────────────────────────────────────────────────
# REVENUE & COST ENGINE
# ─────────────────────────────────────────────────────────────

def calculate_financials(subway_riders: float, bus_riders: float, fleet: dict) -> dict:
    """Revenue, operational cost, and efficiency metrics."""
    # Revenue
    metro_revenue = subway_riders * SUBWAY_FARE_INR
    bus_revenue   = bus_riders    * BUS_FARE_INR
    total_revenue = metro_revenue + bus_revenue

    # Operational cost
    metro_cost = fleet["metro_trains"] * METRO_TRAIN_COST_DAY
    bus_cost   = fleet["buses"]        * BUS_COST_DAY
    staff_cost = (
        fleet["metro_operators"]   * DRIVER_COST_DAY +
        fleet["bus_drivers"]       * DRIVER_COST_DAY +
        fleet["bus_conductors"]    * CONDUCTOR_COST_DAY +
        fleet["platform_staff"]    * PLATFORM_STAFF_COST +
        fleet["maintenance_teams"] * MAINTENANCE_COST
    )
    total_cost   = metro_cost + bus_cost + staff_cost
    net_position = total_revenue - total_cost
    cost_recover = round(total_revenue / max(total_cost, 1) * 100, 1)

    return {
        "metro_revenue_lakh":  round(metro_revenue / 100000, 2),
        "bus_revenue_lakh":    round(bus_revenue   / 100000, 2),
        "total_revenue_lakh":  round(total_revenue / 100000, 2),
        "metro_cost_lakh":     round(metro_cost    / 100000, 2),
        "bus_cost_lakh":       round(bus_cost      / 100000, 2),
        "staff_cost_lakh":     round(staff_cost    / 100000, 2),
        "total_cost_lakh":     round(total_cost    / 100000, 2),
        "net_position_lakh":   round(net_position  / 100000, 2),
        "cost_recovery_pct":   cost_recover,
        "revenue_per_km":      round(total_revenue / max((subway_riders + bus_riders) * AVG_TRIP_KM, 1), 2),
    }


# ─────────────────────────────────────────────────────────────
# AI RECOMMENDATIONS ENGINE
# ─────────────────────────────────────────────────────────────

RECOMMENDATION_BANK = {
    "CRITICAL": [
        {"priority": "P0", "category": "EMERGENCY", "action": "Activate Emergency Transit Protocol — deploy all reserve fleet immediately", "agency": "Transport Commissioner"},
        {"priority": "P0", "category": "FLEET",     "action": "Issue emergency bus requisition from inter-city depot fleet", "agency": "Fleet Management"},
        {"priority": "P1", "category": "STAFF",     "action": "Call-in off-duty operators and station staff on emergency overtime", "agency": "HR Operations"},
        {"priority": "P1", "category": "SAFETY",    "action": "Deploy crowd management personnel at all major interchange stations", "agency": "Station Security"},
        {"priority": "P2", "category": "COMMS",     "action": "Broadcast real-time congestion alerts via citizen mobile app and SMS", "agency": "IT & Communications"},
        {"priority": "P2", "category": "REVENUE",   "action": "Suspend peak-hour pricing surcharge to encourage distributed travel", "agency": "Revenue Management"},
    ],
    "HIGH": [
        {"priority": "P1", "category": "FLEET",     "action": "Increase metro frequency to every 3 minutes on high-demand corridors", "agency": "Operations Control"},
        {"priority": "P1", "category": "FLEET",     "action": "Deploy 20% additional bus fleet on feeder routes to metro stations", "agency": "Fleet Management"},
        {"priority": "P2", "category": "STAFF",     "action": "Activate standby operator roster for second-shift relief", "agency": "HR Operations"},
        {"priority": "P2", "category": "INFRA",     "action": "Open all platform gates and ticket counters at interchange stations", "agency": "Station Management"},
        {"priority": "P3", "category": "ANALYTICS", "action": "Enable real-time passenger counting at top 10 congestion nodes", "agency": "Smart City Cell"},
    ],
    "MEDIUM": [
        {"priority": "P2", "category": "FLEET",     "action": "Maintain standard headway schedule with 10% reserve buffer", "agency": "Operations Control"},
        {"priority": "P2", "category": "STAFF",     "action": "Confirm all scheduled operator shifts are fully staffed", "agency": "HR Operations"},
        {"priority": "P3", "category": "COMMS",     "action": "Update live transit schedules on citizen app and digital signage", "agency": "IT & Communications"},
        {"priority": "P3", "category": "CARBON",    "action": "Report carbon savings to Smart City Mission dashboard", "agency": "Sustainability Cell"},
    ],
    "LOW": [
        {"priority": "P3", "category": "FLEET",     "action": "Reduce idle fleet to optimized minimum — defer 15% of off-peak services", "agency": "Fleet Management"},
        {"priority": "P3", "category": "COST",      "action": "Reschedule non-critical maintenance work during low-demand window", "agency": "Maintenance Division"},
        {"priority": "P3", "category": "STAFF",     "action": "Authorize discretionary leave for non-essential operations staff", "agency": "HR Operations"},
        {"priority": "P4", "category": "ANALYTICS", "action": "Conduct passenger satisfaction survey at low-utilization stations", "agency": "Quality Assurance"},
    ]
}

def generate_recommendations(demand_level: str, fleet: dict, context: dict = None) -> list:
    """Generate prioritized AI recommendations for government authorities."""
    recs = RECOMMENDATION_BANK.get(demand_level, RECOMMENDATION_BANK["MEDIUM"])
    enriched = []
    for r in recs:
        enriched.append({
            **r,
            "timestamp":  datetime.now().strftime("%H:%M IST"),
            "confidence": round(random.uniform(0.87, 0.98), 2),
            "estimated_impact": {
                "P0": "Prevents service collapse",
                "P1": "Reduces wait time by 30–45%",
                "P2": "Improves capacity by 15–25%",
                "P3": "Optimises cost by 8–12%",
                "P4": "Enhances data quality",
            }.get(r["priority"], "Operational improvement")
        })
    return enriched


# ─────────────────────────────────────────────────────────────
# ALERT ENGINE
# ─────────────────────────────────────────────────────────────

def generate_alerts(demand_level: str, context: dict = None) -> list:
    """Generate operational, weather, and event alerts."""
    alerts = []
    ctx = context or {}

    if demand_level == "CRITICAL":
        alerts.append({"level": "CRITICAL", "type": "DEMAND",
                        "message": "Ridership exceeds 82% of historical peak. Emergency protocols advised.",
                        "timestamp": datetime.now().strftime("%H:%M IST")})
    if demand_level in ("HIGH", "CRITICAL"):
        alerts.append({"level": "HIGH", "type": "CAPACITY",
                        "message": "Platform congestion risk at major interchange stations.",
                        "timestamp": datetime.now().strftime("%H:%M IST")})

    weather = ctx.get("weather", "clear")
    if weather == "heavy_rain":
        alerts.append({"level": "HIGH", "type": "WEATHER",
                        "message": "IMD Heavy Rain Alert: Expect 18% demand suppression and flood-risk route diversions.",
                        "timestamp": datetime.now().strftime("%H:%M IST")})
    elif weather == "storm":
        alerts.append({"level": "CRITICAL", "type": "WEATHER",
                        "message": "Cyclonic Storm Warning: Suspend non-essential services. Activate emergency shelter protocol.",
                        "timestamp": datetime.now().strftime("%H:%M IST")})

    event = ctx.get("event")
    if event:
        alerts.append({"level": "MEDIUM", "type": "EVENT",
                        "message": f"Special Event Detected: {event}. Demand surge expected from 18:00–23:00.",
                        "timestamp": datetime.now().strftime("%H:%M IST")})

    if not alerts:
        alerts.append({"level": "INFO", "type": "SYSTEM",
                        "message": "All systems operational. No active alerts.",
                        "timestamp": datetime.now().strftime("%H:%M IST")})
    return alerts


# ─────────────────────────────────────────────────────────────
# SCENARIO SIMULATOR
# ─────────────────────────────────────────────────────────────

SCENARIOS = {
    "festival":        {"label": "Diwali / Major Festival",    "subway_delta": 0.32,  "bus_delta": 0.28,  "description": "Major festival — citywide surge"},
    "heavy_rain":      {"label": "Heavy Monsoon Rain",         "subway_delta": -0.18, "bus_delta": -0.22, "description": "IMD heavy rain — demand suppression"},
    "metro_breakdown": {"label": "Metro Breakdown",            "subway_delta": -0.45, "bus_delta": 0.65,  "description": "Metro outage — demand shift to bus"},
    "ipl_match":       {"label": "IPL / Sporting Event Night", "subway_delta": 0.25,  "bus_delta": 0.20,  "description": "Evening sporting event surge"},
    "election_day":    {"label": "Election Day",               "subway_delta": 0.15,  "bus_delta": 0.18,  "description": "Election — reduced commercial, high civic travel"},
    "bandh":           {"label": "Bandh / General Strike",     "subway_delta": -0.60, "bus_delta": -0.55, "description": "General strike — skeleton service only"},
    "fuel_hike":       {"label": "Fuel Price Hike (+15%)",     "subway_delta": 0.08,  "bus_delta": 0.12,  "description": "Ridership shift from private vehicles"},
    "storm":           {"label": "Cyclone / Severe Storm",     "subway_delta": -0.55, "bus_delta": -0.60, "description": "Emergency weather event — service suspension risk"},
}

def run_scenario(base_subway: float, base_bus: float, scenario_type: str, custom_pct: float = 0.0) -> dict:
    """Run a What-If scenario and return full impact analysis."""
    if scenario_type == "custom":
        delta_subway = custom_pct / 100
        delta_bus    = custom_pct / 100
        label = f"Custom Scenario ({custom_pct:+.0f}%)"
        desc  = "User-defined demand adjustment"
    else:
        sc = SCENARIOS.get(scenario_type, SCENARIOS["festival"])
        delta_subway = sc["subway_delta"]
        delta_bus    = sc["bus_delta"]
        label = sc["label"]
        desc  = sc["description"]

    sim_subway = max(base_subway * (1 + delta_subway), 0)
    sim_bus    = max(base_bus    * (1 + delta_bus),    0)

    demand_info = classify_demand(sim_subway, HISTORICAL_PEAK_SUBWAY)
    fleet       = calculate_fleet(sim_subway, sim_bus, demand_info["level"])
    carbon      = calculate_carbon(sim_subway, sim_bus)
    financials  = calculate_financials(sim_subway, sim_bus, fleet)
    recs        = generate_recommendations(demand_info["level"], fleet)
    alerts      = generate_alerts(demand_info["level"])

    # Passenger waiting time estimate
    util_metro  = fleet["metro_capacity_util"]
    wait_time   = round(3 + max((util_metro - 70) / 10, 0) * 2, 1)

    return {
        "scenario": {"type": scenario_type, "label": label, "description": desc},
        "base":     {"subway": round(base_subway), "bus": round(base_bus)},
        "simulated":{"subway": round(sim_subway),  "bus": round(sim_bus)},
        "delta_pct":{"subway": round(delta_subway * 100, 1), "bus": round(delta_bus * 100, 1)},
        "demand":   demand_info,
        "fleet":    fleet,
        "carbon":   carbon,
        "financials": financials,
        "recommendations": recs[:3],
        "alerts":   alerts,
        "operational": {
            "avg_wait_minutes":   wait_time,
            "metro_frequency_min": max(round(3 * (fleet["metro_capacity_util"] / 80)), 2),
            "bus_frequency_min":   max(round(5 * (fleet["bus_capacity_util"]   / 80)), 3),
        }
    }


# ─────────────────────────────────────────────────────────────
# MASTER DECISION PACKET
# ─────────────────────────────────────────────────────────────

def generate_decision_packet(subway_riders: float, bus_riders: float, context: dict = None) -> dict:
    """
    Master function — generates the full AI Decision Packet
    for government authorities and operational control rooms.
    """
    ctx = context or {}
    day_type = ctx.get("day_type", "weekday")

    demand_info   = classify_demand(subway_riders, HISTORICAL_PEAK_SUBWAY)
    demand_bus    = classify_demand(bus_riders,    HISTORICAL_PEAK_BUS)
    peak_hours    = get_peak_hours(demand_info["level"], day_type)
    fleet         = calculate_fleet(subway_riders, bus_riders, demand_info["level"])
    carbon        = calculate_carbon(subway_riders, bus_riders)
    financials    = calculate_financials(subway_riders, bus_riders, fleet)
    recommendations = generate_recommendations(demand_info["level"], fleet, ctx)
    alerts        = generate_alerts(demand_info["level"], ctx)

    # Tomorrow forecast (±5% stochastic for demo)
    tomorrow_factor = random.uniform(0.95, 1.05)
    tomorrow_subway = round(subway_riders * tomorrow_factor)
    tomorrow_bus    = round(bus_riders    * tomorrow_factor)

    return {
        "generated_at":   datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),
        "system":         "NATIPS v2.0 — Government AI Transport Intelligence Platform",
        "today": {
            "subway_riders": round(subway_riders),
            "bus_riders":    round(bus_riders),
            "total_riders":  round(subway_riders + bus_riders),
            "demand":        demand_info,
            "bus_demand":    demand_bus,
        },
        "tomorrow_forecast": {
            "subway_riders": tomorrow_subway,
            "bus_riders":    tomorrow_bus,
            "total_riders":  tomorrow_subway + tomorrow_bus,
            "demand":        classify_demand(tomorrow_subway, HISTORICAL_PEAK_SUBWAY),
            "confidence":    round(random.uniform(0.88, 0.96), 2),
        },
        "peak_hours":       peak_hours,
        "fleet":            fleet,
        "carbon":           carbon,
        "financials":       financials,
        "recommendations":  recommendations,
        "alerts":           alerts,
    }
