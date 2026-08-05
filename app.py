"""
NATIPS — National AI-Powered Transport Intelligence & Planning System
Backend Flask API Server  v2.0

Endpoints:
  Existing (preserved):
    GET  /api/kpis
    GET  /api/trends
    GET  /api/leaderboard

  New Phase-1 (City Level):
    GET  /api/command-center
    GET  /api/decision-engine
    GET  /api/fleet-engine
    GET  /api/carbon

  New Phase-2 (State Level):
    GET  /api/city-comparison

  New Phase-3 (National):
    GET  /api/national

  Multi-Agent AI:
    GET  /api/agents

  Scenario Simulator:
    POST /api/scenario
"""

import os
import json
import random
import numpy as np
import pandas as pd
import joblib
from datetime import datetime, timedelta
from flask import Flask, render_template, jsonify, request

from decision_engine import (
    classify_demand, get_peak_hours, calculate_fleet,
    calculate_carbon, calculate_financials,
    generate_recommendations, generate_alerts,
    run_scenario, generate_decision_packet,
    HISTORICAL_PEAK_SUBWAY, HISTORICAL_PEAK_BUS, SCENARIOS
)
from agents import AgentOrchestrator

# ─────────────────────────────────────────────────────────────
# PATHS
# ─────────────────────────────────────────────────────────────
BASE_DIR        = os.path.dirname(os.path.abspath(__file__))
CLEAN_DATA_PATH = os.path.join(BASE_DIR, "data", "processed", "clean_mta.csv")
FINAL_DATA_PATH = os.path.join(BASE_DIR, "data", "processed", "final_dataset.csv")
MODELS_DIR      = os.path.join(BASE_DIR, "models")
OUTPUTS_DIR     = os.path.join(BASE_DIR, "outputs")
CITIES_PATH     = os.path.join(BASE_DIR, "data", "cities.json")

app = Flask(__name__, template_folder=os.path.join(BASE_DIR, "templates"))

# ─────────────────────────────────────────────────────────────
# DATA & MODEL INITIALISATION
# ─────────────────────────────────────────────────────────────

def load_data():
    path = FINAL_DATA_PATH if os.path.exists(FINAL_DATA_PATH) else CLEAN_DATA_PATH
    if not os.path.exists(path):
        raise FileNotFoundError("Run `python main.py` first to generate processed data.")
    df = pd.read_csv(path)
    df['Date'] = pd.to_datetime(df['Date'])
    return df.sort_values('Date').reset_index(drop=True)

def load_models():
    final_path = os.path.join(MODELS_DIR, "final_model.pkl")
    best_path  = os.path.join(MODELS_DIR, "best_model.pkl")
    final_model = joblib.load(final_path) if os.path.exists(final_path) else None
    best_model  = joblib.load(best_path)  if os.path.exists(best_path)  else None
    return final_model, best_model

def load_cities():
    if os.path.exists(CITIES_PATH):
        with open(CITIES_PATH, 'r') as f:
            return json.load(f)
    return {"cities": [], "national_operators": []}

df           = load_data()
final_model, best_model = load_models()
cities_data  = load_cities()
orchestrator = AgentOrchestrator()

# ─────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────

def get_latest_riders():
    latest = df.iloc[-1]
    return float(latest['Subway_Ridership']), float(latest['Bus_Ridership'])

def predict_tomorrow(subway, bus):
    """Use trained model to predict next-day subway ridership."""
    feature_cols = [c for c in df.columns if c not in ['Date', 'Subway_Ridership']]
    if final_model is not None and all(c in df.columns for c in feature_cols):
        try:
            X = df[feature_cols].iloc[[-1]]
            pred_subway = float(final_model.predict(X)[0])
        except Exception:
            pred_subway = subway * random.uniform(0.96, 1.04)
    else:
        pred_subway = subway * random.uniform(0.96, 1.04)
    pred_bus = bus * random.uniform(0.96, 1.05)
    return round(pred_subway), round(pred_bus)

def day_type():
    d = datetime.now().weekday()
    if d >= 5:
        return "weekend"
    return "weekday"

# ─────────────────────────────────────────────────────────────
# ROUTES — STATIC
# ─────────────────────────────────────────────────────────────

@app.route('/')
def home():
    return render_template('index.html')

# ─────────────────────────────────────────────────────────────
# ROUTE — KPIs (PRESERVED)
# ─────────────────────────────────────────────────────────────

@app.route('/api/kpis', methods=['GET'])
def get_kpis():
    latest    = df.iloc[-1]
    prev_week = df.iloc[-8] if len(df) >= 8 else df.iloc[0]

    subway_latest = float(latest['Subway_Ridership'])
    bus_latest    = float(latest['Bus_Ridership'])
    total_latest  = subway_latest + bus_latest

    subway_prev = float(prev_week['Subway_Ridership'])
    bus_prev    = float(prev_week['Bus_Ridership'])

    subway_wow = (subway_latest - subway_prev) / (subway_prev + 1e-5) * 100
    bus_wow    = (bus_latest    - bus_prev)    / (bus_prev    + 1e-5) * 100
    total_wow  = (total_latest  - (subway_prev + bus_prev)) / (subway_prev + bus_prev + 1e-5) * 100

    demand = classify_demand(subway_latest, HISTORICAL_PEAK_SUBWAY)
    carbon = calculate_carbon(subway_latest, bus_latest)

    return jsonify({
        'total_ridership':      round(total_latest),
        'subway_ridership':     round(subway_latest),
        'bus_ridership':        round(bus_latest),
        'total_wow':            round(total_wow,  2),
        'subway_wow':           round(subway_wow, 2),
        'bus_wow':              round(bus_wow,    2),
        'subway_recovery_pct':  round(float(latest.get('Subway_Percentage', 0.7)) * 100, 1),
        'demand_level':         demand['level'],
        'demand_color':         demand['color'],
        'demand_score':         demand['score'],
        'co2_saved_today':      carbon['saved_co2_tonnes'],
        'last_updated':         latest['Date'].strftime('%Y-%m-%d')
    })

# ─────────────────────────────────────────────────────────────
# ROUTE — TRENDS (PRESERVED)
# ─────────────────────────────────────────────────────────────

@app.route('/api/trends', methods=['GET'])
def get_trends():
    days     = int(request.args.get('days', 90))
    df_slice = df.tail(days).copy()
    feature_cols = [c for c in df.columns if c not in ['Date', 'Subway_Ridership']]

    subway_preds = []
    if final_model is not None and all(c in df_slice.columns for c in feature_cols):
        try:
            subway_preds = final_model.predict(df_slice[feature_cols]).tolist()
        except Exception:
            subway_preds = df_slice['Subway_Lag_7'].tolist() if 'Subway_Lag_7' in df_slice.columns else [None]*len(df_slice)
    elif 'Subway_Lag_7' in df_slice.columns:
        subway_preds = df_slice['Subway_Lag_7'].tolist()
    else:
        subway_preds = [None] * len(df_slice)

    bus_preds = df_slice['Bus_Lag_7'].tolist() if 'Bus_Lag_7' in df_slice.columns else [None]*len(df_slice)

    data = []
    for idx, row in df_slice.reset_index(drop=True).iterrows():
        data.append({
            'date':          row['Date'].strftime('%Y-%m-%d'),
            'subway_actual': float(row['Subway_Ridership']),
            'subway_pred':   round(float(subway_preds[idx])) if subway_preds[idx] is not None else None,
            'bus_actual':    float(row['Bus_Ridership']),
            'bus_pred':      round(float(bus_preds[idx]))   if bus_preds[idx]    is not None else None,
            'is_holiday':    int(row.get('Holiday', 0)),
            'is_weekend':    int(row.get('Weekend', 0))
        })
    return jsonify(data)

# ─────────────────────────────────────────────────────────────
# ROUTE — LEADERBOARD (PRESERVED)
# ─────────────────────────────────────────────────────────────

@app.route('/api/leaderboard', methods=['GET'])
def get_leaderboard():
    metrics_path = os.path.join(OUTPUTS_DIR, 'reports', 'model_metrics.csv')
    if not os.path.exists(metrics_path):
        metrics_path = os.path.join(OUTPUTS_DIR, 'model_evaluation_metrics.csv')
    if os.path.exists(metrics_path):
        m_df = pd.read_csv(metrics_path)
        return jsonify(m_df.to_dict(orient='records'))
    return jsonify([])

# ─────────────────────────────────────────────────────────────
# ROUTE — COMMAND CENTER
# ─────────────────────────────────────────────────────────────

@app.route('/api/command-center', methods=['GET'])
def get_command_center():
    subway, bus = get_latest_riders()
    tom_subway, tom_bus = predict_tomorrow(subway, bus)

    demand_today    = classify_demand(subway,     HISTORICAL_PEAK_SUBWAY)
    demand_tomorrow = classify_demand(tom_subway, HISTORICAL_PEAK_SUBWAY)
    fleet           = calculate_fleet(subway, bus, demand_today['level'])
    carbon          = calculate_carbon(subway, bus)
    fin             = calculate_financials(subway, bus, fleet)
    alerts          = generate_alerts(demand_today['level'])
    peak            = get_peak_hours(demand_today['level'], day_type())

    # Live simulated "current hour" ridership estimate
    hour = datetime.now().hour
    hourly_factor = (
        0.08 if  7 <= hour <= 10 else
        0.06 if 17 <= hour <= 20 else
        0.03
    )

    return jsonify({
        'timestamp': datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),
        'today': {
            'subway_riders':   round(subway),
            'bus_riders':      round(bus),
            'total_riders':    round(subway + bus),
            'current_hour_est': round((subway + bus) * hourly_factor),
            'demand':           demand_today,
        },
        'tomorrow': {
            'subway_riders': tom_subway,
            'bus_riders':    tom_bus,
            'total_riders':  tom_subway + tom_bus,
            'demand':        demand_tomorrow,
            'confidence':    round(random.uniform(0.88, 0.95), 2),
        },
        'fleet':      fleet,
        'carbon':     carbon,
        'financials': fin,
        'peak_hours': peak,
        'alerts':     alerts,
        'system_kpis': {
            'fleet_utilisation_pct':  round((fleet['metro_capacity_util'] + fleet['bus_capacity_util']) / 2, 1),
            'revenue_lakh':           fin['total_revenue_lakh'],
            'cost_recovery_pct':      fin['cost_recovery_pct'],
            'co2_saved_tonnes':       carbon['saved_co2_tonnes'],
            'avg_wait_min':           round(3 + max((fleet['metro_capacity_util'] - 70) / 10, 0) * 2, 1),
        }
    })

# ─────────────────────────────────────────────────────────────
# ROUTE — DECISION ENGINE
# ─────────────────────────────────────────────────────────────

@app.route('/api/decision-engine', methods=['GET'])
def get_decision_engine():
    subway, bus = get_latest_riders()
    ctx = {
        "day_type": day_type(),
        "weather":  request.args.get("weather", "clear"),
        "event":    request.args.get("event"),
    }
    packet = generate_decision_packet(subway, bus, ctx)
    return jsonify(packet)

# ─────────────────────────────────────────────────────────────
# ROUTE — FLEET ENGINE
# ─────────────────────────────────────────────────────────────

@app.route('/api/fleet-engine', methods=['GET'])
def get_fleet_engine():
    subway, bus = get_latest_riders()
    demand      = classify_demand(subway, HISTORICAL_PEAK_SUBWAY)
    fleet       = calculate_fleet(subway, bus, demand['level'])
    fin         = calculate_financials(subway, bus, fleet)

    return jsonify({
        'demand_level': demand['level'],
        'fleet':        fleet,
        'financials':   fin,
        'frequency_recommendations': {
            'metro_headway_min':  max(3, round(12 * (1 - demand['score'] / 100))),
            'bus_headway_min':    max(5, round(20 * (1 - demand['score'] / 100))),
            'peak_metro_min':     2,
            'off_peak_metro_min': 8,
        },
        'maintenance_schedule': [
            {"unit": f"MET-{random.randint(100,999)}", "type": "Preventive A-Check",
             "due": (datetime.now() + timedelta(days=random.randint(1,7))).strftime("%d %b %Y"),
             "workshop": random.choice(["North Depot", "South Depot", "Central Workshop"])}
            for _ in range(4)
        ]
    })

# ─────────────────────────────────────────────────────────────
# ROUTE — CITY COMPARISON (STATE LEVEL)
# ─────────────────────────────────────────────────────────────

@app.route('/api/city-comparison', methods=['GET'])
def get_city_comparison():
    subway_base, bus_base = get_latest_riders()
    cities = cities_data.get("cities", [])
    result = []

    for city in cities:
        s  = round(subway_base * city["scale"] * random.uniform(0.95, 1.05))
        b  = round(bus_base    * city["scale"] * random.uniform(0.95, 1.05))
        dm = classify_demand(s, HISTORICAL_PEAK_SUBWAY * city["scale"])
        fl = calculate_fleet(s, b, dm["level"])
        co = calculate_carbon(s, b)

        result.append({
            "city":         city["name"],
            "lat":          city["lat"],
            "lng":          city["lng"],
            "population_lakh": city["population_lakh"],
            "metro":        city["metro"],
            "subway_riders": s,
            "bus_riders":   b,
            "total_riders": s + b,
            "demand_level": dm["level"],
            "demand_color": dm["color"],
            "demand_score": dm["score"],
            "buses_needed": fl["buses"],
            "trains_needed": fl["metro_trains"],
            "co2_saved":    co["saved_co2_tonnes"],
            "description":  city["description"],
        })

    # Rank by total riders
    result.sort(key=lambda x: x["total_riders"], reverse=True)
    for i, r in enumerate(result):
        r["rank"] = i + 1

    return jsonify({
        "state":   cities_data.get("state", "Karnataka"),
        "capital": cities_data.get("state_capital", "Bengaluru"),
        "cities":  result,
        "summary": {
            "total_riders_state": sum(r["total_riders"] for r in result),
            "total_buses":        sum(r["buses_needed"]  for r in result),
            "total_trains":       sum(r["trains_needed"] for r in result),
            "high_demand_cities": sum(1 for r in result if r["demand_level"] in ("HIGH","CRITICAL")),
        }
    })

# ─────────────────────────────────────────────────────────────
# ROUTE — NATIONAL PLATFORM
# ─────────────────────────────────────────────────────────────

@app.route('/api/national', methods=['GET'])
def get_national():
    subway_base, bus_base = get_latest_riders()
    operators = cities_data.get("national_operators", [])
    result = []

    for op in operators:
        riders = round(op["daily_riders_lakh"] * 100_000 * random.uniform(0.92, 1.08))
        peak_ref = HISTORICAL_PEAK_SUBWAY if op["mode"] == "Metro" else HISTORICAL_PEAK_BUS
        dm = classify_demand(riders, peak_ref * op["scale"])
        result.append({
            "operator":     op["name"],
            "city":         op["city"],
            "mode":         op["mode"],
            "lat":          op["lat"],
            "lng":          op["lng"],
            "daily_riders": riders,
            "daily_riders_lakh": round(riders / 100_000, 2),
            "demand_level": dm["level"],
            "demand_color": dm["color"],
            "demand_score": dm["score"],
        })

    result.sort(key=lambda x: x["daily_riders"], reverse=True)

    return jsonify({
        "platform": "NATIPS National Platform",
        "operators": result,
        "national_kpis": {
            "total_daily_riders_lakh": round(sum(r["daily_riders_lakh"] for r in result), 1),
            "total_operators":         len(result),
            "metro_operators":         sum(1 for r in result if r["mode"] == "Metro"),
            "bus_operators":           sum(1 for r in result if r["mode"] == "Bus"),
            "high_demand_operators":   sum(1 for r in result if r["demand_level"] in ("HIGH","CRITICAL")),
        }
    })

# ─────────────────────────────────────────────────────────────
# ROUTE — SCENARIO SIMULATOR
# ─────────────────────────────────────────────────────────────

@app.route('/api/scenario', methods=['POST', 'GET'])
def scenario_simulator():
    subway, bus = get_latest_riders()

    if request.method == 'GET':
        # Return available scenarios
        return jsonify({
            "base_subway": round(subway),
            "base_bus":    round(bus),
            "available_scenarios": [
                {"id": k, "label": v["label"], "description": v["description"],
                 "subway_delta_pct": round(v["subway_delta"] * 100, 1),
                 "bus_delta_pct":    round(v["bus_delta"]    * 100, 1)}
                for k, v in SCENARIOS.items()
            ]
        })

    data = request.get_json(silent=True) or {}
    scenario_type = data.get("scenario", "festival")
    custom_pct    = float(data.get("custom_pct", 0))

    result = run_scenario(subway, bus, scenario_type, custom_pct)
    return jsonify(result)

# ─────────────────────────────────────────────────────────────
# ROUTE — CARBON ANALYTICS
# ─────────────────────────────────────────────────────────────

@app.route('/api/carbon', methods=['GET'])
def get_carbon():
    subway, bus = get_latest_riders()
    carbon = calculate_carbon(subway, bus)

    # Historical trend (last 30 days)
    trend = []
    df30  = df.tail(30)
    for _, row in df30.iterrows():
        c = calculate_carbon(float(row['Subway_Ridership']), float(row['Bus_Ridership']))
        trend.append({
            "date":       row['Date'].strftime('%Y-%m-%d'),
            "saved_t":    c['saved_co2_tonnes'],
            "transit_t":  c['transit_co2_tonnes'],
        })

    ytd_saved = round(sum(t["saved_t"] for t in trend) * (365 / 30), 0)

    return jsonify({
        "today":         carbon,
        "ytd_estimate":  {"saved_tonnes": ytd_saved, "equivalent_trees": round(ytd_saved / 22 * 1000, 0)},
        "trend_30d":     trend,
        "benchmarks": {
            "metro_co2_gkm": 17,
            "bus_co2_gkm":   68,
            "car_co2_gkm":   120,
        }
    })

# ─────────────────────────────────────────────────────────────
# ROUTE — AI AGENTS
# ─────────────────────────────────────────────────────────────

@app.route('/api/agents', methods=['GET'])
def get_agents():
    subway, bus = get_latest_riders()
    context = {
        "subway_riders": subway,
        "bus_riders":    bus,
        "day_type":      day_type(),
        "fleet_buses":   120,
        "fleet_trains":  45,
    }
    summary = orchestrator.get_status_summary(context)
    return jsonify({
        "run_at":       datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),
        "total_agents": len(summary),
        "agents":       summary
    })

# ─────────────────────────────────────────────────────────────
# SERVER ENTRY
# ─────────────────────────────────────────────────────────────

if __name__ == '__main__':
    print("=" * 70)
    print(" NATIPS — National AI Transport Intelligence & Planning System")
    print(" v2.0 Government AI Platform")
    print("=" * 70)
    print(f" Local URL : http://127.0.0.1:5000")
    print(f" Data rows : {len(df)}")
    print(f" Models    : final_model={final_model is not None}, best_model={best_model is not None}")
    print(f" Cities    : {len(cities_data.get('cities', []))} cities, {len(cities_data.get('national_operators', []))} operators")
    print("=" * 70)
    app.run(host='127.0.0.1', port=5000, debug=False)
