"""
NATIPS — FastAPI + WebSocket Server  v2.0
Production-grade async backend replacing Flask.

Run with:
    pip install -r requirements.txt
    python fastapi_app.py

Endpoints:
  GET  /                      — Government Command Center Dashboard
  GET  /api/kpis              — KPI summary
  GET  /api/trends            — Historical + forecast trend data
  GET  /api/command-center    — Full command center packet
  GET  /api/decision-engine   — AI decision packet
  GET  /api/fleet-engine      — Fleet allocation
  GET  /api/city-comparison   — State-level multi-city
  GET  /api/national          — National operators
  POST /api/scenario          — What-if simulator
  GET  /api/agents            — AI Agent status
  GET  /api/carbon            — Carbon analytics
  GET  /api/leaderboard       — ML model leaderboard

  [NEW] GET  /api/weather     — Live weather for all cities
  [NEW] GET  /api/events      — Live scraped events
  [NEW] GET  /api/news        — Live transit news alerts
  [NEW] GET  /api/live-fleet  — Current vehicle positions (REST snapshot)
  [NEW] WS   /ws/live-fleet   — Real-time vehicle GPS stream (WebSocket)
"""

import os
import sys
import json
import random
import asyncio
import numpy as np
import pandas as pd
import joblib

from datetime import datetime, timedelta
from typing import Optional, List

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request, Query
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles

# ── Local modules ──────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from config import FASTAPI_PORT, HOST, WS_FLEET_INTERVAL_SEC
from decision_engine import (
    classify_demand, get_peak_hours, calculate_fleet,
    calculate_carbon, calculate_financials, generate_recommendations,
    generate_alerts, run_scenario, generate_decision_packet,
    HISTORICAL_PEAK_SUBWAY, HISTORICAL_PEAK_BUS, SCENARIOS
)
from agents import AgentOrchestrator

# Integrations (graceful import)
try:
    from integrations.weather_api   import get_weather, get_all_cities_weather, get_demand_factor
    from integrations.gtfs_realtime import get_vehicle_positions, get_fleet_summary
    INTEGRATIONS_OK = True
except ImportError:
    INTEGRATIONS_OK = False

# Scrapers (graceful import)
try:
    from scrapers.event_scraper import get_upcoming_events, get_today_events, get_demand_multiplier
    from scrapers.news_scraper  import get_transit_alerts, get_demand_adjustment, get_alert_level
    SCRAPERS_OK = True
except ImportError:
    SCRAPERS_OK = False

# ─────────────────────────────────────────────────────────────
# APP INIT
# ─────────────────────────────────────────────────────────────
app = FastAPI(
    title="NATIPS — National AI Transport Intelligence & Planning System",
    description="Government AI Platform for Public Transport Decision Support",
    version="2.0.0",
)

templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

# Static files (if directory exists)
static_dir = os.path.join(BASE_DIR, "static")
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

# ─────────────────────────────────────────────────────────────
# DATA & MODEL LOAD
# ─────────────────────────────────────────────────────────────
CLEAN_DATA_PATH = os.path.join(BASE_DIR, "data", "processed", "clean_mta.csv")
FINAL_DATA_PATH = os.path.join(BASE_DIR, "data", "processed", "final_dataset.csv")
MODELS_DIR      = os.path.join(BASE_DIR, "models")
OUTPUTS_DIR     = os.path.join(BASE_DIR, "outputs")
CITIES_PATH     = os.path.join(BASE_DIR, "data", "cities.json")

def _load_data():
    path = FINAL_DATA_PATH if os.path.exists(FINAL_DATA_PATH) else CLEAN_DATA_PATH
    df = pd.read_csv(path)
    df["Date"] = pd.to_datetime(df["Date"])
    return df.sort_values("Date").reset_index(drop=True)

def _load_models():
    final = joblib.load(os.path.join(MODELS_DIR, "final_model.pkl")) if os.path.exists(os.path.join(MODELS_DIR, "final_model.pkl")) else None
    best  = joblib.load(os.path.join(MODELS_DIR, "best_model.pkl"))  if os.path.exists(os.path.join(MODELS_DIR, "best_model.pkl"))  else None
    return final, best

def _load_cities():
    if os.path.exists(CITIES_PATH):
        with open(CITIES_PATH) as f:
            return json.load(f)
    return {"cities": [], "national_operators": []}

df            = _load_data()
final_model, best_model = _load_models()
cities_data   = _load_cities()
orchestrator  = AgentOrchestrator()

# ─────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────
def _latest_riders():
    row = df.iloc[-1]
    return float(row["Subway_Ridership"]), float(row["Bus_Ridership"])

def _day_type():
    return "weekend" if datetime.now().weekday() >= 5 else "weekday"

def _predict_tomorrow(subway, bus):
    feature_cols = [c for c in df.columns if c not in ["Date", "Subway_Ridership"]]
    if final_model is not None and all(c in df.columns for c in feature_cols):
        try:
            pred = float(final_model.predict(df[feature_cols].iloc[[-1]])[0])
            return round(pred), round(bus * random.uniform(0.97, 1.05))
        except Exception:
            pass
    return round(subway * random.uniform(0.96, 1.04)), round(bus * random.uniform(0.96, 1.05))

def _json(data):
    return JSONResponse(content=data)

# ─────────────────────────────────────────────────────────────
# WEBSOCKET CONNECTION MANAGER
# ─────────────────────────────────────────────────────────────
class ConnectionManager:
    def __init__(self):
        self.active: List[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, data: dict):
        payload = json.dumps(data)
        to_remove = []
        for ws in self.active:
            try:
                await ws.send_text(payload)
            except Exception:
                to_remove.append(ws)
        for ws in to_remove:
            self.disconnect(ws)

manager = ConnectionManager()

# ─────────────────────────────────────────────────────────────
# BACKGROUND TASK — broadcast vehicle positions
# ─────────────────────────────────────────────────────────────
async def broadcast_fleet_positions():
    """Broadcast live vehicle positions to all connected WebSocket clients."""
    while True:
        await asyncio.sleep(WS_FLEET_INTERVAL_SEC)
        if not manager.active:
            continue
        try:
            positions = get_vehicle_positions() if INTEGRATIONS_OK else _mock_positions()
            subway, bus = _latest_riders()
            demand = classify_demand(subway, HISTORICAL_PEAK_SUBWAY)
            await manager.broadcast({
                "type":        "fleet_update",
                "timestamp":   datetime.now().strftime("%H:%M:%S IST"),
                "vehicles":    positions[:40],   # cap payload
                "demand_level": demand["level"],
                "demand_color": demand["color"],
            })
        except Exception:
            pass

def _mock_positions():
    """Minimal mock positions if integrations not available."""
    cities = [
        {"city":"Bengaluru","lat":12.9716,"lng":77.5946},
        {"city":"Delhi",    "lat":28.7041,"lng":77.1025},
        {"city":"Mumbai",   "lat":19.0760,"lng":72.8777},
    ]
    positions = []
    for c in cities:
        for i in range(4):
            positions.append({
                "vehicle_id": f"{c['city'][:3].upper()}-{random.randint(1000,9999)}",
                "city":       c["city"],
                "type":       random.choice(["Metro","Bus"]),
                "lat":        round(c["lat"] + random.uniform(-0.05, 0.05), 6),
                "lng":        round(c["lng"] + random.uniform(-0.05, 0.05), 6),
                "speed_kmh":  round(random.uniform(15, 55), 1),
                "occupancy":  random.choice(["LOW","MEDIUM","HIGH"]),
                "timestamp":  datetime.now().strftime("%H:%M:%S"),
            })
    return positions

@app.on_event("startup")
async def startup():
    asyncio.create_task(broadcast_fleet_positions())
    print("=" * 70)
    print(" NATIPS v2.0 — FastAPI + WebSocket Government AI Platform")
    print(f" Dashboard  : http://{HOST}:{FASTAPI_PORT}")
    print(f" WebSocket  : ws://{HOST}:{FASTAPI_PORT}/ws/live-fleet")
    print(f" Data rows  : {len(df)}")
    print(f" Integrations: {'ON' if INTEGRATIONS_OK else 'OFF (mock mode)'}")
    print(f" Scrapers   : {'ON' if SCRAPERS_OK else 'OFF (mock mode)'}")
    print("=" * 70)

# ─────────────────────────────────────────────────────────────
# ROUTES — STATIC
# ─────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    html_path = os.path.join(BASE_DIR, "templates", "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        return HTMLResponse(content=f.read())

# ─────────────────────────────────────────────────────────────
# WEBSOCKET — LIVE FLEET
# ─────────────────────────────────────────────────────────────
@app.websocket("/ws/live-fleet")
async def ws_live_fleet(websocket: WebSocket):
    """WebSocket endpoint — streams vehicle GPS positions every N seconds."""
    await manager.connect(websocket)
    # Send immediate snapshot on connect
    try:
        positions = get_vehicle_positions() if INTEGRATIONS_OK else _mock_positions()
        await websocket.send_text(json.dumps({
            "type":      "fleet_update",
            "timestamp": datetime.now().strftime("%H:%M:%S IST"),
            "vehicles":  positions[:40],
        }))
        while True:
            # Keep alive — actual broadcasts happen in background task
            await asyncio.sleep(30)
            await websocket.send_text(json.dumps({"type": "ping"}))
    except (WebSocketDisconnect, Exception):
        manager.disconnect(websocket)

# ─────────────────────────────────────────────────────────────
# REST — PRESERVED (same as app.py)
# ─────────────────────────────────────────────────────────────
@app.get("/api/kpis")
async def get_kpis():
    latest    = df.iloc[-1]
    prev_week = df.iloc[-8] if len(df) >= 8 else df.iloc[0]
    s = float(latest["Subway_Ridership"]); b = float(latest["Bus_Ridership"])
    sp= float(prev_week["Subway_Ridership"]); bp = float(prev_week["Bus_Ridership"])
    demand = classify_demand(s, HISTORICAL_PEAK_SUBWAY)
    carbon = calculate_carbon(s, b)

    # Adjust ridership with live data if available
    news_adj   = get_demand_adjustment("Bengaluru") if SCRAPERS_OK else 0.0
    event_mult = get_demand_multiplier("bengaluru") if SCRAPERS_OK else 1.0

    return {
        "total_ridership":     round((s+b) * event_mult * (1+news_adj)),
        "subway_ridership":    round(s),
        "bus_ridership":       round(b),
        "total_wow":           round((s+b-(sp+bp))/(sp+bp+1e-5)*100, 2),
        "subway_wow":          round((s-sp)/(sp+1e-5)*100, 2),
        "bus_wow":             round((b-bp)/(bp+1e-5)*100, 2),
        "subway_recovery_pct": round(float(latest.get("Subway_Percentage", 0.7))*100, 1),
        "demand_level":        demand["level"],
        "demand_color":        demand["color"],
        "demand_score":        demand["score"],
        "co2_saved_today":     carbon["saved_co2_tonnes"],
        "last_updated":        latest["Date"].strftime("%Y-%m-%d"),
        "event_multiplier":    event_mult,
        "news_adjustment":     news_adj,
    }

@app.get("/api/trends")
async def get_trends(days: int = Query(default=90)):
    df_slice = df.tail(days).copy()
    feature_cols = [c for c in df.columns if c not in ["Date","Subway_Ridership"]]
    subway_preds = []
    if final_model is not None and all(c in df_slice.columns for c in feature_cols):
        try:
            subway_preds = final_model.predict(df_slice[feature_cols]).tolist()
        except Exception:
            subway_preds = df_slice.get("Subway_Lag_7", pd.Series([None]*len(df_slice))).tolist()
    bus_preds = df_slice.get("Bus_Lag_7", pd.Series([None]*len(df_slice))).tolist()
    data = []
    for idx, row in df_slice.reset_index(drop=True).iterrows():
        data.append({
            "date":          row["Date"].strftime("%Y-%m-%d"),
            "subway_actual": float(row["Subway_Ridership"]),
            "subway_pred":   round(float(subway_preds[idx])) if idx < len(subway_preds) and subway_preds[idx] else None,
            "bus_actual":    float(row["Bus_Ridership"]),
            "bus_pred":      round(float(bus_preds[idx]))    if idx < len(bus_preds)    and bus_preds[idx]    else None,
            "is_holiday":    int(row.get("Holiday", 0)),
            "is_weekend":    int(row.get("Weekend", 0)),
        })
    return data

@app.get("/api/leaderboard")
async def get_leaderboard():
    for path in [
        os.path.join(OUTPUTS_DIR, "reports", "model_metrics.csv"),
        os.path.join(OUTPUTS_DIR, "model_evaluation_metrics.csv"),
    ]:
        if os.path.exists(path):
            return pd.read_csv(path).to_dict(orient="records")
    return []

@app.get("/api/command-center")
async def get_command_center():
    subway, bus = _latest_riders()
    tom_sub, tom_bus = _predict_tomorrow(subway, bus)
    d  = classify_demand(subway, HISTORICAL_PEAK_SUBWAY)
    dt = classify_demand(tom_sub, HISTORICAL_PEAK_SUBWAY)
    fl = calculate_fleet(subway, bus, d["level"])
    co = calculate_carbon(subway, bus)
    fn = calculate_financials(subway, bus, fl)
    al = generate_alerts(d["level"])
    pk = get_peak_hours(d["level"], _day_type())
    hr = datetime.now().hour
    hf = 0.08 if 7<=hr<=10 else 0.06 if 17<=hr<=20 else 0.03
    return {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),
        "today":    {"subway_riders":round(subway),"bus_riders":round(bus),"total_riders":round(subway+bus),"current_hour_est":round((subway+bus)*hf),"demand":d},
        "tomorrow": {"subway_riders":tom_sub,"bus_riders":tom_bus,"total_riders":tom_sub+tom_bus,"demand":dt,"confidence":round(random.uniform(0.88,0.95),2)},
        "fleet":fl,"carbon":co,"financials":fn,"peak_hours":pk,"alerts":al,
        "system_kpis":{"fleet_utilisation_pct":round((fl["metro_capacity_util"]+fl["bus_capacity_util"])/2,1),"revenue_lakh":fn["total_revenue_lakh"],"cost_recovery_pct":fn["cost_recovery_pct"],"co2_saved_tonnes":co["saved_co2_tonnes"],"avg_wait_min":round(3+max((fl["metro_capacity_util"]-70)/10,0)*2,1)},
    }

@app.get("/api/decision-engine")
async def get_decision_engine(weather: str = "clear", event: Optional[str] = None):
    subway, bus = _latest_riders()
    ctx = {"day_type": _day_type(), "weather": weather, "event": event}
    return generate_decision_packet(subway, bus, ctx)

@app.get("/api/fleet-engine")
async def get_fleet_engine():
    subway, bus = _latest_riders()
    d = classify_demand(subway, HISTORICAL_PEAK_SUBWAY)
    fl = calculate_fleet(subway, bus, d["level"])
    fn = calculate_financials(subway, bus, fl)
    return {
        "demand_level": d["level"], "fleet": fl, "financials": fn,
        "frequency_recommendations": {
            "metro_headway_min": max(3, round(12*(1-d["score"]/100))),
            "bus_headway_min":   max(5, round(20*(1-d["score"]/100))),
            "peak_metro_min": 2, "off_peak_metro_min": 8,
        },
        "maintenance_schedule": [
            {"unit":f"MET-{random.randint(100,999)}","type":"Preventive A-Check",
             "due":(datetime.now()+timedelta(days=random.randint(1,7))).strftime("%d %b %Y"),
             "workshop":random.choice(["North Depot","South Depot","Central Workshop"])}
            for _ in range(4)
        ],
    }

@app.get("/api/city-comparison")
async def get_city_comparison():
    subway, bus = _latest_riders()
    cities = cities_data.get("cities", [])
    result = []
    for city in cities:
        s = round(subway*city["scale"]*random.uniform(0.95,1.05))
        b = round(bus   *city["scale"]*random.uniform(0.95,1.05))
        dm= classify_demand(s, HISTORICAL_PEAK_SUBWAY*city["scale"])
        fl= calculate_fleet(s, b, dm["level"])
        co= calculate_carbon(s, b)
        cname = city.get("name") or city.get("city", "City")
        result.append({**city, "city": cname, "name": cname, "subway_riders":s, "bus_riders":b, "total_riders":s+b,
            "demand_level":dm["level"], "demand_color":dm["color"], "demand_score":dm["score"],
            "buses_needed":fl["buses"], "trains_needed":fl["metro_trains"], "co2_saved":co["saved_co2_tonnes"]})
    result.sort(key=lambda x: x["total_riders"], reverse=True)
    for i,r in enumerate(result): r["rank"]=i+1
    return {"state":cities_data.get("state","Karnataka"), "capital":cities_data.get("state_capital","Bengaluru"),
            "cities":result, "summary":{"total_riders_state":sum(r["total_riders"] for r in result),
            "total_buses":sum(r["buses_needed"] for r in result), "total_trains":sum(r["trains_needed"] for r in result),
            "high_demand_cities":sum(1 for r in result if r["demand_level"] in ("HIGH","CRITICAL"))}}

@app.get("/api/national")
async def get_national():
    operators = cities_data.get("national_operators", [])
    result = []
    for op in operators:
        riders = round(op["daily_riders_lakh"]*100_000*random.uniform(0.92,1.08))
        peak_ref = HISTORICAL_PEAK_SUBWAY if op["mode"]=="Metro" else HISTORICAL_PEAK_BUS
        dm = classify_demand(riders, peak_ref*op["scale"])
        oname = op.get("name") or op.get("operator", "Operator")
        result.append({**op, "operator": oname, "name": oname, "daily_riders":riders, "daily_riders_lakh":round(riders/100_000,2),
                        "demand_level":dm["level"], "demand_color":dm["color"], "demand_score":dm["score"]})
    result.sort(key=lambda x:x["daily_riders"],reverse=True)
    return {"platform":"NATIPS National Platform","operators":result,
            "national_kpis":{"total_daily_riders_lakh":round(sum(r["daily_riders_lakh"] for r in result),1),
            "total_operators":len(result),"metro_operators":sum(1 for r in result if r["mode"]=="Metro"),
            "bus_operators":sum(1 for r in result if r["mode"]=="Bus"),
            "high_demand_operators":sum(1 for r in result if r["demand_level"] in ("HIGH","CRITICAL"))}}

@app.post("/api/scenario")
async def scenario_simulator(request: Request):
    body = await request.json()
    subway, bus = _latest_riders()
    return run_scenario(subway, bus, body.get("scenario","festival"), float(body.get("custom_pct",0)))

@app.get("/api/scenario")
async def scenario_list():
    subway, bus = _latest_riders()
    return {"base_subway":round(subway),"base_bus":round(bus),
            "available_scenarios":[{"id":k,"label":v["label"],"description":v["description"],
            "subway_delta_pct":round(v["subway_delta"]*100,1),"bus_delta_pct":round(v["bus_delta"]*100,1)}
            for k,v in SCENARIOS.items()]}

@app.get("/api/agents")
async def get_agents():
    subway, bus = _latest_riders()
    summary = orchestrator.get_status_summary({"subway_riders":subway,"bus_riders":bus,"day_type":_day_type(),"fleet_buses":120,"fleet_trains":45})
    return {"run_at":datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),"total_agents":len(summary),"agents":summary}

@app.get("/api/carbon")
async def get_carbon():
    subway, bus = _latest_riders()
    carbon = calculate_carbon(subway, bus)
    trend = []
    for _, row in df.tail(30).iterrows():
        c = calculate_carbon(float(row["Subway_Ridership"]), float(row["Bus_Ridership"]))
        trend.append({"date":row["Date"].strftime("%Y-%m-%d"),"saved_t":c["saved_co2_tonnes"],"transit_t":c["transit_co2_tonnes"]})
    ytd = round(sum(t["saved_t"] for t in trend)*(365/30),0)
    return {"today":carbon,"ytd_estimate":{"saved_tonnes":ytd,"equivalent_trees":round(ytd/22*1000,0)},
            "trend_30d":trend,"benchmarks":{"metro_co2_gkm":17,"bus_co2_gkm":68,"car_co2_gkm":120}}

# ─────────────────────────────────────────────────────────────
# REST — NEW LIVE DATA ENDPOINTS
# ─────────────────────────────────────────────────────────────
@app.get("/api/weather")
async def get_weather_api():
    """Live weather for all target cities (OWM or mock)."""
    if INTEGRATIONS_OK:
        cities_weather = get_all_cities_weather()
    else:
        cities_weather = [{"city":"Bengaluru","condition":"Clear","temperature_c":28.5,
                           "humidity_pct":72,"wind_kmh":14,"demand_factor":1.00,
                           "imd_alert":None,"source":"mock","fetched_at":datetime.now().strftime("%H:%M IST")}]
    return {"source": "openweathermap" if INTEGRATIONS_OK else "mock", "cities": cities_weather,
            "fetched_at": datetime.now().strftime("%H:%M:%S IST")}

@app.get("/api/events")
async def get_events_api(city: str = "bengaluru"):
    """Upcoming large events scraped from public sources."""
    if SCRAPERS_OK:
        events = get_upcoming_events(city)
    else:
        events = [{"name":"Bengaluru Tech Summit 2026","type":"Conference","attendance":12000,
                   "date":(datetime.now()+timedelta(days=3)).strftime("%Y-%m-%d"),"source":"mock",
                   "demand_multiplier":1.18,"city":"Bengaluru","venue":"BIEC"}]
    return {"city": city, "events": events, "count": len(events),
            "today_multiplier": get_demand_multiplier(city) if SCRAPERS_OK else 1.0}

@app.get("/api/news")
async def get_news_api():
    """Live transit disruption alerts from RSS feeds."""
    alerts = get_transit_alerts() if SCRAPERS_OK else []
    if not alerts:
        alerts = [{"headline":"All systems operational","level":"INFO","category":"SYSTEM",
                   "demand_delta":0.0,"city":"Bengaluru","actionable":"No action required.",
                   "source":"mock","timestamp":datetime.now().strftime("%Y-%m-%d %H:%M")}]
    return {"alerts": alerts, "count": len(alerts),
            "highest_level": alerts[0]["level"] if alerts else "INFO",
            "fetched_at": datetime.now().strftime("%H:%M:%S IST")}

@app.get("/api/live-fleet")
async def get_live_fleet(city: Optional[str] = None):
    """REST snapshot of current vehicle positions."""
    positions = get_vehicle_positions(city) if INTEGRATIONS_OK else _mock_positions()
    if city:
        positions = [p for p in positions if p["city"].lower() == city.lower()]
    summary = get_fleet_summary() if INTEGRATIONS_OK else {"total_vehicles": len(positions), "source": "mock"}
    return {"positions": positions[:50], "summary": summary,
            "fetched_at": datetime.now().strftime("%H:%M:%S IST")}

# ─────────────────────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import os as _os
    _port = int(_os.environ.get("PORT", FASTAPI_PORT))
    _host = _os.environ.get("HOST", HOST)
    uvicorn.run(
        "fastapi_app:app",
        host=_host,
        port=_port,
        reload=False,
        log_level="info",
    )
