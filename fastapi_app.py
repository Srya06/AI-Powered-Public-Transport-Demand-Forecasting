"""
NATIPS — FastAPI + WebSocket Server  v2.1 (Security Hardened)
Production-grade async backend with:
- JWT + HttpOnly Cookie Authentication & bcrypt Password Hashing
- Role-Based Access Control (viewer < operator < admin)
- Protected Admin Management & Security Audit Routes (/api/admin/*)
- Sliding-Window Rate Limiting & CSRF Origin Validation
- Strict CORS Whitelist & Hardened HTTP Security Headers (CSP, HSTS, X-Frame-Options)
- Strict Pydantic Input Validation, Sanitization & Debug Mode OFF
"""

import asyncio
import json
import logging
import math
import os
import random
import re
import sqlite3
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Dict, List, Literal, Optional

import joblib
import numpy as np
import pandas as pd
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

# ── Local modules ──────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from config import (
    ALLOWED_CITY_SLUGS,
    ALLOWED_ORIGINS,
    DEBUG,
    FASTAPI_PORT,
    FEATURE_LIVE_GTFS,
    FEATURE_LIVE_WEATHER,
    GOOGLE_MAPS_KEY,
    HOST,
    JWT_SECRET_EPHEMERAL,
    MAX_WS_CONNECTIONS_PER_IP,
    NEWSAPI_KEY,
    OPENWEATHER_API_KEY,
    TOMTOM_API_KEY,
    WS_FLEET_INTERVAL_SEC,
)
from decision_engine import (
    HISTORICAL_PEAK_BUS,
    HISTORICAL_PEAK_SUBWAY,
    SCENARIOS,
    calculate_carbon,
    calculate_financials,
    calculate_fleet,
    classify_demand,
    generate_alerts,
    generate_decision_packet,
    get_peak_hours,
    run_scenario,
)
from agents import AgentOrchestrator
from security.auth import (
    USERNAME_RE,
    authenticate_user,
    authenticate_websocket,
    clear_auth_cookie,
    create_access_token,
    get_client_ip,
    get_current_user,
    require_roles,
    revoke_user_token,
    set_auth_cookie,
    validate_password_strength,
)
from security.database import (
    create_user,
    delete_user,
    get_audit_logs,
    get_user_by_username,
    init_db,
    list_users,
    log_audit,
    update_user_password,
    update_user_role_status,
    verify_password,
)
from security.middleware import SecurityMiddleware, rate_limiter, sanitize_text

# Integrations (graceful import)
try:
    from integrations.weather_api import get_all_cities_weather
    from integrations.gtfs_realtime import get_fleet_summary, get_vehicle_positions
    INTEGRATIONS_OK = True
except ImportError:
    INTEGRATIONS_OK = False

# Scrapers (graceful import)
try:
    from scrapers.event_scraper import clear_event_cache, get_demand_multiplier, get_upcoming_events
    from scrapers.news_scraper import clear_news_cache, get_demand_adjustment, get_transit_alerts
    SCRAPERS_OK = True
except ImportError:
    SCRAPERS_OK = False

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("natips")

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
    df_loaded = pd.read_csv(path)
    df_loaded["Date"] = pd.to_datetime(df_loaded["Date"])
    return df_loaded.sort_values("Date").reset_index(drop=True)


def _load_models():
    final = joblib.load(os.path.join(MODELS_DIR, "final_model.pkl")) if os.path.exists(os.path.join(MODELS_DIR, "final_model.pkl")) else None
    best  = joblib.load(os.path.join(MODELS_DIR, "best_model.pkl"))  if os.path.exists(os.path.join(MODELS_DIR, "best_model.pkl"))  else None
    return final, best


def _load_cities():
    if os.path.exists(CITIES_PATH):
        with open(CITIES_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {"cities": [], "national_operators": []}


df = _load_data()
final_model, best_model = _load_models()
cities_data = _load_cities()
orchestrator = AgentOrchestrator()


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


def _mock_positions():
    cities = [
        {"city": "Bengaluru", "lat": 12.9716, "lng": 77.5946},
        {"city": "Delhi",     "lat": 28.7041, "lng": 77.1025},
        {"city": "Mumbai",    "lat": 19.0760, "lng": 72.8777},
    ]
    positions = []
    for c in cities:
        for _ in range(4):
            positions.append({
                "vehicle_id": f"{c['city'][:3].upper()}-{random.randint(1000,9999)}",
                "city":       c["city"],
                "type":       random.choice(["Metro", "Bus"]),
                "lat":        round(c["lat"] + random.uniform(-0.05, 0.05), 6),
                "lng":        round(c["lng"] + random.uniform(-0.05, 0.05), 6),
                "speed_kmh":  round(random.uniform(15, 55), 1),
                "occupancy":  random.choice(["LOW", "MEDIUM", "HIGH"]),
                "timestamp":  datetime.now().strftime("%H:%M:%S"),
            })
    return positions


# ─────────────────────────────────────────────────────────────
# WEBSOCKET CONNECTION MANAGER (with Per-IP Cap)
# ─────────────────────────────────────────────────────────────
class ConnectionManager:
    def __init__(self):
        self.active: List[WebSocket] = []
        self._ip_counts: Dict[str, int] = {}

    async def connect(self, ws: WebSocket, client_ip: str) -> bool:
        if self._ip_counts.get(client_ip, 0) >= MAX_WS_CONNECTIONS_PER_IP:
            return False
        await ws.accept()
        self.active.append(ws)
        self._ip_counts[client_ip] = self._ip_counts.get(client_ip, 0) + 1
        return True

    def disconnect(self, ws: WebSocket, client_ip: str = ""):
        if ws in self.active:
            self.active.remove(ws)
        if client_ip and client_ip in self._ip_counts:
            self._ip_counts[client_ip] = max(0, self._ip_counts[client_ip] - 1)
            if self._ip_counts[client_ip] == 0:
                del self._ip_counts[client_ip]

    async def broadcast(self, data: dict):
        payload = json.dumps(data)
        to_remove = []
        for ws in list(self.active):
            try:
                await ws.send_text(payload)
            except Exception:
                to_remove.append(ws)
        for ws in to_remove:
            ip = ws.client.host if ws.client else ""
            self.disconnect(ws, ip)


manager = ConnectionManager()


async def broadcast_fleet_positions():
    """Broadcast live vehicle positions to authenticated WebSocket clients."""
    while True:
        await asyncio.sleep(WS_FLEET_INTERVAL_SEC)
        if not manager.active:
            continue
        try:
            positions = get_vehicle_positions() if INTEGRATIONS_OK else _mock_positions()
            subway, _ = _latest_riders()
            demand = classify_demand(subway, HISTORICAL_PEAK_SUBWAY)
            await manager.broadcast({
                "type":         "fleet_update",
                "timestamp":    datetime.now().strftime("%H:%M:%S IST"),
                "vehicles":     positions[:40],
                "demand_level": demand["level"],
                "demand_color": demand["color"],
            })
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────
# APP LIFESPAN & SECURITY MIDDLEWARE
# ─────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    bg_task = asyncio.create_task(broadcast_fleet_positions())
    logger.info("NATIPS v2.1 Security-Hardened Platform started on http://%s:%s (debug=%s)", HOST, FASTAPI_PORT, DEBUG)
    if JWT_SECRET_EPHEMERAL:
        logger.warning("JWT_SECRET_KEY not set in .env — using ephemeral runtime key.")
    try:
        yield
    finally:
        bg_task.cancel()


app = FastAPI(
    title="NATIPS — National AI Transport Intelligence & Planning System",
    description="Government AI Platform for Public Transport Decision Support",
    version="2.1.0",
    debug=DEBUG,
    docs_url="/docs" if DEBUG else None,
    redoc_url="/redoc" if DEBUG else None,
    openapi_url="/openapi.json" if DEBUG else None,
    lifespan=lifespan,
)

# Strict CORS whitelist (NO wildcard '*' with credentials)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With", "X-CSRF-Token"],
)

# Unified Security Headers, Rate Limiter, CSRF & Sensitive Path Blocker
app.add_middleware(SecurityMiddleware)

# Static files (only if dedicated /static dir exists)
static_dir = os.path.join(BASE_DIR, "static")
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Prevent internal stack traces or filesystem paths from leaking to clients."""
    logger.error("Unhandled error on %s: %s", request.url.path, type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


# ─────────────────────────────────────────────────────────────
# PYDANTIC REQUEST SCHEMAS (Strict Validation & Sanitization)
# ─────────────────────────────────────────────────────────────
class LoginRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


class CreateUserRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    full_name: str = Field(..., min_length=2, max_length=80)
    role: Literal["admin", "operator", "viewer"]
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("username")
    @classmethod
    def check_username(cls, v: str) -> str:
        clean = v.strip().lower()
        if not USERNAME_RE.match(clean):
            raise ValueError("Username may only contain letters, digits, underscores, dots, or hyphens (3-32 chars).")
        return clean

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, v: str) -> str:
        clean = sanitize_text(v, 80)
        if len(clean) < 2:
            raise ValueError("Full name must be at least 2 valid characters.")
        return clean


class UpdateUserRequest(BaseModel):
    role: Optional[Literal["admin", "operator", "viewer"]] = None
    is_active: Optional[bool] = None


class ScenarioRequest(BaseModel):
    scenario: str = Field(default="festival", min_length=1, max_length=40)
    custom_pct: float = Field(default=0.0, ge=-80.0, le=200.0)

    @field_validator("scenario")
    @classmethod
    def check_scenario(cls, v: str) -> str:
        clean = v.strip().lower()
        if clean not in SCENARIOS:
            raise ValueError("Unsupported scenario identifier.")
        return clean

    @field_validator("custom_pct")
    @classmethod
    def check_finite(cls, v: float) -> float:
        if not math.isfinite(v):
            raise ValueError("custom_pct must be a finite number.")
        return v


# ─────────────────────────────────────────────────────────────
# PUBLIC ROUTES (Dashboard Shell + Liveness Healthcheck)
# ─────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def home():
    html_path = os.path.join(BASE_DIR, "templates", "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        return HTMLResponse(content=f.read())


@app.get("/api/health")
async def healthcheck():
    return {"status": "ok", "service": "NATIPS", "version": "2.1.0"}


# ─────────────────────────────────────────────────────────────
# AUTHENTICATION ROUTES
# ─────────────────────────────────────────────────────────────
@app.post("/api/auth/login")
async def login(payload: LoginRequest, request: Request, response: Response):
    ip = get_client_ip(request)
    user = authenticate_user(payload.username, payload.password, ip)
    token, _jti, expires = create_access_token(user["username"], user["role"])
    set_auth_cookie(response, token)
    return {
        "authenticated": True,
        "user": {
            "username":  user["username"],
            "full_name": user["full_name"],
            "role":      user["role"],
        },
        "expires_at": expires.isoformat(),
    }


@app.post("/api/auth/logout")
async def logout(request: Request, response: Response, current_user: Dict = Depends(get_current_user)):
    revoke_user_token(current_user)
    clear_auth_cookie(response)
    log_audit(current_user["username"], current_user["role"], "LOGOUT", "/api/auth/logout", get_client_ip(request), 200, "Token revoked")
    return {"authenticated": False, "message": "Signed out successfully."}


@app.get("/api/auth/me")
async def auth_me(current_user: Dict = Depends(get_current_user)):
    return {
        "authenticated": True,
        "user": {
            "username":  current_user["username"],
            "full_name": current_user["full_name"],
            "role":      current_user["role"],
        },
    }


@app.post("/api/auth/change-password")
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    current_user: Dict = Depends(get_current_user),
):
    user = get_user_by_username(current_user["username"])
    if not user or not verify_password(payload.current_password, user["password_hash"]):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")

    ok, msg = validate_password_strength(payload.new_password)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)

    revoke_user_token(current_user)
    update_user_password(current_user["username"], payload.new_password)
    new_token, _, expires = create_access_token(current_user["username"], current_user["role"])
    set_auth_cookie(response, new_token)
    log_audit(current_user["username"], current_user["role"], "PASSWORD_CHANGED", "/api/auth/change-password", get_client_ip(request), 200, "Session rotated")
    return {"status": "ok", "message": "Password updated and session rotated.", "expires_at": expires.isoformat()}


# ─────────────────────────────────────────────────────────────
# PROTECTED ADMIN ROUTES (Strictly role == 'admin')
# ─────────────────────────────────────────────────────────────
@app.get("/api/admin/security-status")
async def admin_security_status(
    request: Request,
    current_user: Dict = Depends(require_roles("admin")),
):
    users = list_users()
    logs = get_audit_logs(limit=25)
    log_audit(current_user["username"], current_user["role"], "VIEW_SECURITY_STATUS", "/api/admin/security-status", get_client_ip(request), 200)
    return {
        "debug_mode": DEBUG,
        "docs_exposed": DEBUG,
        "jwt_secret_from_env": not JWT_SECRET_EPHEMERAL,
        "allowed_origins": ALLOWED_ORIGINS,
        "rate_limiter": rate_limiter.stats(),
        "active_ws_clients": len(manager.active),
        "total_users": len(users),
        "active_users": sum(1 for u in users if u["is_active"]),
        "recent_audit_events": len(logs),
        "api_keys_configured": {
            "OPENWEATHER_API_KEY": bool(OPENWEATHER_API_KEY),
            "NEWSAPI_KEY":         bool(NEWSAPI_KEY),
            "TOMTOM_API_KEY":      bool(TOMTOM_API_KEY),
            "GOOGLE_MAPS_KEY":     bool(GOOGLE_MAPS_KEY),
        },
        "features": {
            "live_weather_owm": FEATURE_LIVE_WEATHER,
            "live_gtfs_rt":     FEATURE_LIVE_GTFS,
        },
    }


@app.get("/api/admin/users")
async def admin_list_users(
    request: Request,
    current_user: Dict = Depends(require_roles("admin")),
):
    log_audit(current_user["username"], current_user["role"], "LIST_USERS", "/api/admin/users", get_client_ip(request), 200)
    return {"users": list_users()}


@app.post("/api/admin/users", status_code=201)
async def admin_create_user(
    payload: CreateUserRequest,
    request: Request,
    current_user: Dict = Depends(require_roles("admin")),
):
    ok, msg = validate_password_strength(payload.password)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    try:
        created = create_user(payload.username, payload.full_name, payload.role, payload.password)
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Username already exists.")
    log_audit(current_user["username"], current_user["role"], "CREATE_USER", "/api/admin/users", get_client_ip(request), 201, f"Created {created['username']} ({created['role']})")
    return {"user": created}


@app.patch("/api/admin/users/{username}")
async def admin_update_user(
    username: str,
    payload: UpdateUserRequest,
    request: Request,
    current_user: Dict = Depends(require_roles("admin")),
):
    target = username.strip().lower()
    if not USERNAME_RE.match(target):
        raise HTTPException(status_code=400, detail="Invalid username format.")
    if target == current_user["username"]:
        if payload.is_active is False or (payload.role and payload.role != "admin"):
            raise HTTPException(status_code=400, detail="Administrators cannot demote or deactivate their own account.")
    updated = update_user_role_status(target, role=payload.role, is_active=payload.is_active)
    if not updated:
        raise HTTPException(status_code=404, detail="User not found.")
    log_audit(current_user["username"], current_user["role"], "UPDATE_USER", f"/api/admin/users/{target}", get_client_ip(request), 200, f"role={updated['role']} active={updated['is_active']}")
    return {"user": updated}


@app.delete("/api/admin/users/{username}")
async def admin_delete_user(
    username: str,
    request: Request,
    current_user: Dict = Depends(require_roles("admin")),
):
    target = username.strip().lower()
    if not USERNAME_RE.match(target):
        raise HTTPException(status_code=400, detail="Invalid username format.")
    if target == current_user["username"]:
        raise HTTPException(status_code=400, detail="Administrators cannot delete their own account.")
    if not delete_user(target):
        raise HTTPException(status_code=404, detail="User not found.")
    log_audit(current_user["username"], current_user["role"], "DELETE_USER", f"/api/admin/users/{target}", get_client_ip(request), 200, f"Deleted {target}")
    return {"deleted": True, "username": target}


@app.get("/api/admin/audit-logs")
async def admin_audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    current_user: Dict = Depends(require_roles("admin")),
):
    return {"logs": get_audit_logs(limit=limit)}


@app.post("/api/admin/clear-cache")
async def admin_clear_cache(
    request: Request,
    current_user: Dict = Depends(require_roles("admin")),
):
    if SCRAPERS_OK:
        clear_event_cache()
        clear_news_cache()
    log_audit(current_user["username"], current_user["role"], "CLEAR_CACHE", "/api/admin/clear-cache", get_client_ip(request), 200, "Scraper caches cleared")
    return {"status": "ok", "message": "All scraper caches cleared."}


# ─────────────────────────────────────────────────────────────
# WEBSOCKET — AUTHENTICATED LIVE FLEET TELEMETRY
# ─────────────────────────────────────────────────────────────
@app.websocket("/ws/live-fleet")
async def ws_live_fleet(websocket: WebSocket):
    """Authenticated WebSocket endpoint — streams vehicle GPS positions every N seconds."""
    user = authenticate_websocket(websocket)
    if not user:
        await websocket.close(code=1008, reason="Authentication required")
        return

    client_ip = websocket.client.host if websocket.client else "unknown"
    connected = await manager.connect(websocket, client_ip)
    if not connected:
        await websocket.close(code=1008, reason="Too many concurrent connections")
        return

    try:
        positions = get_vehicle_positions() if INTEGRATIONS_OK else _mock_positions()
        await websocket.send_text(json.dumps({
            "type":      "fleet_update",
            "timestamp": datetime.now().strftime("%H:%M:%S IST"),
            "vehicles":  positions[:40],
        }))
        while True:
            await asyncio.sleep(30)
            await websocket.send_text(json.dumps({"type": "ping"}))
    except (WebSocketDisconnect, Exception):
        manager.disconnect(websocket, client_ip)


# ─────────────────────────────────────────────────────────────
# AUTHENTICATED ANALYTICS ROUTES (viewer, operator, admin)
# ─────────────────────────────────────────────────────────────
@app.get("/api/kpis")
async def get_kpis(current_user: Dict = Depends(require_roles("viewer", "operator", "admin"))):
    latest    = df.iloc[-1]
    prev_week = df.iloc[-8] if len(df) >= 8 else df.iloc[0]
    s = float(latest["Subway_Ridership"]); b = float(latest["Bus_Ridership"])
    sp = float(prev_week["Subway_Ridership"]); bp = float(prev_week["Bus_Ridership"])
    demand = classify_demand(s, HISTORICAL_PEAK_SUBWAY)
    carbon = calculate_carbon(s, b)
    news_adj   = get_demand_adjustment("Bengaluru") if SCRAPERS_OK else 0.0
    event_mult = get_demand_multiplier("bengaluru") if SCRAPERS_OK else 1.0
    return {
        "total_ridership":     round((s + b) * event_mult * (1 + news_adj)),
        "subway_ridership":    round(s),
        "bus_ridership":       round(b),
        "total_wow":           round((s + b - (sp + bp)) / (sp + bp + 1e-5) * 100, 2),
        "subway_wow":          round((s - sp) / (sp + 1e-5) * 100, 2),
        "bus_wow":             round((b - bp) / (bp + 1e-5) * 100, 2),
        "subway_recovery_pct": round(float(latest.get("Subway_Percentage", 0.7)) * 100, 1),
        "demand_level":        demand["level"],
        "demand_color":        demand["color"],
        "demand_score":        demand["score"],
        "co2_saved_today":     carbon["saved_co2_tonnes"],
        "last_updated":        latest["Date"].strftime("%Y-%m-%d"),
        "event_multiplier":    event_mult,
        "news_adjustment":     news_adj,
    }


@app.get("/api/trends")
async def get_trends(
    days: int = Query(default=90, ge=7, le=1095),
    current_user: Dict = Depends(require_roles("viewer", "operator", "admin")),
):
    df_slice = df.tail(days).copy()
    feature_cols = [c for c in df.columns if c not in ["Date", "Subway_Ridership"]]
    subway_preds = []
    if final_model is not None and all(c in df_slice.columns for c in feature_cols):
        try:
            subway_preds = final_model.predict(df_slice[feature_cols]).tolist()
        except Exception:
            subway_preds = df_slice.get("Subway_Lag_7", pd.Series([None] * len(df_slice))).tolist()
    bus_preds = df_slice.get("Bus_Lag_7", pd.Series([None] * len(df_slice))).tolist()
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


@app.get("/api/command-center")
async def get_command_center(current_user: Dict = Depends(require_roles("viewer", "operator", "admin"))):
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
    hf = 0.08 if 7 <= hr <= 10 else 0.06 if 17 <= hr <= 20 else 0.03
    return {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),
        "today":    {"subway_riders": round(subway), "bus_riders": round(bus), "total_riders": round(subway + bus), "current_hour_est": round((subway + bus) * hf), "demand": d},
        "tomorrow": {"subway_riders": tom_sub, "bus_riders": tom_bus, "total_riders": tom_sub + tom_bus, "demand": dt, "confidence": round(random.uniform(0.88, 0.95), 2)},
        "fleet": fl, "carbon": co, "financials": fn, "peak_hours": pk, "alerts": al,
        "system_kpis": {
            "fleet_utilisation_pct": round((fl["metro_capacity_util"] + fl["bus_capacity_util"]) / 2, 1),
            "revenue_lakh":          fn["total_revenue_lakh"],
            "cost_recovery_pct":     fn["cost_recovery_pct"],
            "co2_saved_tonnes":      co["saved_co2_tonnes"],
            "avg_wait_min":          round(3 + max((fl["metro_capacity_util"] - 70) / 10, 0) * 2, 1),
        },
    }


@app.get("/api/city-comparison")
async def get_city_comparison(current_user: Dict = Depends(require_roles("viewer", "operator", "admin"))):
    subway, bus = _latest_riders()
    cities = cities_data.get("cities", [])
    result = []
    for city in cities:
        s = round(subway * city["scale"] * random.uniform(0.95, 1.05))
        b = round(bus    * city["scale"] * random.uniform(0.95, 1.05))
        dm = classify_demand(s, HISTORICAL_PEAK_SUBWAY * city["scale"])
        fl = calculate_fleet(s, b, dm["level"])
        co = calculate_carbon(s, b)
        cname = city.get("name") or city.get("city", "City")
        result.append({
            **city, "city": cname, "name": cname, "subway_riders": s, "bus_riders": b, "total_riders": s + b,
            "demand_level": dm["level"], "demand_color": dm["color"], "demand_score": dm["score"],
            "buses_needed": fl["buses"], "trains_needed": fl["metro_trains"], "co2_saved": co["saved_co2_tonnes"],
        })
    result.sort(key=lambda x: x["total_riders"], reverse=True)
    for i, r in enumerate(result):
        r["rank"] = i + 1
    return {
        "state": cities_data.get("state", "Karnataka"),
        "capital": cities_data.get("state_capital", "Bengaluru"),
        "cities": result,
        "summary": {
            "total_riders_state": sum(r["total_riders"] for r in result),
            "total_buses":        sum(r["buses_needed"] for r in result),
            "total_trains":       sum(r["trains_needed"] for r in result),
            "high_demand_cities": sum(1 for r in result if r["demand_level"] in ("HIGH", "CRITICAL")),
        },
    }


@app.get("/api/national")
async def get_national(current_user: Dict = Depends(require_roles("viewer", "operator", "admin"))):
    operators = cities_data.get("national_operators", [])
    result = []
    for op in operators:
        riders = round(op["daily_riders_lakh"] * 100_000 * random.uniform(0.92, 1.08))
        peak_ref = HISTORICAL_PEAK_SUBWAY if op["mode"] == "Metro" else HISTORICAL_PEAK_BUS
        dm = classify_demand(riders, peak_ref * op["scale"])
        oname = op.get("name") or op.get("operator", "Operator")
        result.append({
            **op, "operator": oname, "name": oname, "daily_riders": riders,
            "daily_riders_lakh": round(riders / 100_000, 2),
            "demand_level": dm["level"], "demand_color": dm["color"], "demand_score": dm["score"],
        })
    result.sort(key=lambda x: x["daily_riders"], reverse=True)
    return {
        "platform": "NATIPS National Platform",
        "operators": result,
        "national_kpis": {
            "total_daily_riders_lakh": round(sum(r["daily_riders_lakh"] for r in result), 1),
            "total_operators":         len(result),
            "metro_operators":         sum(1 for r in result if r["mode"] == "Metro"),
            "bus_operators":           sum(1 for r in result if r["mode"] == "Bus"),
            "high_demand_operators":   sum(1 for r in result if r["demand_level"] in ("HIGH", "CRITICAL")),
        },
    }


@app.get("/api/carbon")
async def get_carbon(current_user: Dict = Depends(require_roles("viewer", "operator", "admin"))):
    subway, bus = _latest_riders()
    carbon = calculate_carbon(subway, bus)
    trend = []
    for _, row in df.tail(30).iterrows():
        c = calculate_carbon(float(row["Subway_Ridership"]), float(row["Bus_Ridership"]))
        trend.append({"date": row["Date"].strftime("%Y-%m-%d"), "saved_t": c["saved_co2_tonnes"], "transit_t": c["transit_co2_tonnes"]})
    ytd = round(sum(t["saved_t"] for t in trend) * (365 / 30), 0)
    return {
        "today": carbon,
        "ytd_estimate": {"saved_tonnes": ytd, "equivalent_trees": round(ytd / 22 * 1000, 0)},
        "trend_30d": trend,
        "benchmarks": {"metro_co2_gkm": 17, "bus_co2_gkm": 68, "car_co2_gkm": 120},
    }


@app.get("/api/scenario")
async def scenario_list(current_user: Dict = Depends(require_roles("viewer", "operator", "admin"))):
    subway, bus = _latest_riders()
    return {
        "base_subway": round(subway),
        "base_bus":    round(bus),
        "available_scenarios": [
            {
                "id": k, "label": v["label"], "description": v["description"],
                "subway_delta_pct": round(v["subway_delta"] * 100, 1),
                "bus_delta_pct":    round(v["bus_delta"] * 100, 1),
            }
            for k, v in SCENARIOS.items()
        ],
    }


# ─────────────────────────────────────────────────────────────
# OPERATOR & ADMIN ROUTES (Operations, Fleet Sizing, AI Engines)
# ─────────────────────────────────────────────────────────────
@app.post("/api/scenario")
async def scenario_simulator(
    payload: ScenarioRequest,
    request: Request,
    current_user: Dict = Depends(require_roles("operator", "admin")),
):
    subway, bus = _latest_riders()
    log_audit(current_user["username"], current_user["role"], "RUN_SCENARIO", "/api/scenario", get_client_ip(request), 200, f"scenario={payload.scenario} custom_pct={payload.custom_pct}")
    return run_scenario(subway, bus, payload.scenario, payload.custom_pct)


@app.get("/api/decision-engine")
async def get_decision_engine(
    weather: str = Query(default="clear", max_length=32),
    event: Optional[str] = Query(default=None, max_length=48),
    current_user: Dict = Depends(require_roles("operator", "admin")),
):
    safe_weather = re.sub(r"[^a-zA-Z0-9_\- ]", "", weather).strip().lower() or "clear"
    safe_event = re.sub(r"[^a-zA-Z0-9_\- ]", "", event).strip() if event else None
    subway, bus = _latest_riders()
    ctx = {"day_type": _day_type(), "weather": safe_weather, "event": safe_event}
    return generate_decision_packet(subway, bus, ctx)


@app.get("/api/fleet-engine")
async def get_fleet_engine(current_user: Dict = Depends(require_roles("operator", "admin"))):
    subway, bus = _latest_riders()
    d = classify_demand(subway, HISTORICAL_PEAK_SUBWAY)
    fl = calculate_fleet(subway, bus, d["level"])
    fn = calculate_financials(subway, bus, fl)
    return {
        "demand_level": d["level"], "fleet": fl, "financials": fn,
        "frequency_recommendations": {
            "metro_headway_min": max(3, round(12 * (1 - d["score"] / 100))),
            "bus_headway_min":   max(5, round(20 * (1 - d["score"] / 100))),
            "peak_metro_min": 2, "off_peak_metro_min": 8,
        },
        "maintenance_schedule": [
            {
                "unit": f"MET-{random.randint(100,999)}",
                "type": "Preventive A-Check",
                "due": (datetime.now() + timedelta(days=random.randint(1, 7))).strftime("%d %b %Y"),
                "workshop": random.choice(["North Depot", "South Depot", "Central Workshop"]),
            }
            for _ in range(4)
        ],
    }


@app.get("/api/agents")
async def get_agents(current_user: Dict = Depends(require_roles("operator", "admin"))):
    subway, bus = _latest_riders()
    summary = orchestrator.get_status_summary({
        "subway_riders": subway, "bus_riders": bus,
        "day_type": _day_type(), "fleet_buses": 120, "fleet_trains": 45,
    })
    return {"run_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"), "total_agents": len(summary), "agents": summary}


@app.get("/api/leaderboard")
async def get_leaderboard(current_user: Dict = Depends(require_roles("operator", "admin"))):
    for path in [
        os.path.join(OUTPUTS_DIR, "reports", "model_metrics.csv"),
        os.path.join(OUTPUTS_DIR, "model_evaluation_metrics.csv"),
    ]:
        if os.path.exists(path):
            return pd.read_csv(path).to_dict(orient="records")
    return []


# ─────────────────────────────────────────────────────────────
# LIVE DATA ENDPOINTS (Force-Refresh Restricted to Operator/Admin)
# ─────────────────────────────────────────────────────────────
@app.get("/api/weather")
async def get_weather_api(
    force: bool = False,
    current_user: Dict = Depends(require_roles("viewer", "operator", "admin")),
):
    if force and current_user["role"] not in ("operator", "admin"):
        raise HTTPException(status_code=403, detail="Force-refreshing external APIs requires operator or admin role.")
    if INTEGRATIONS_OK:
        cities_weather = get_all_cities_weather(force=force)
    else:
        cities_weather = [{
            "city": "Bengaluru", "condition": "Clear", "temperature_c": 28.5,
            "humidity_pct": 72, "wind_kmh": 14, "demand_factor": 1.00,
            "imd_alert": None, "source": "mock", "fetched_at": datetime.now().strftime("%H:%M IST"),
        }]
    src = cities_weather[0].get("source", "mock") if cities_weather else "mock"
    return {"source": src, "cities": cities_weather, "fetched_at": datetime.now().strftime("%H:%M:%S IST")}


@app.get("/api/events")
async def get_events_api(
    city: str = Query(default="bengaluru", max_length=32),
    force: bool = False,
    current_user: Dict = Depends(require_roles("viewer", "operator", "admin")),
):
    city_slug = city.strip().lower()
    if city_slug not in ALLOWED_CITY_SLUGS:
        raise HTTPException(status_code=400, detail="Unsupported city parameter.")
    if force and current_user["role"] not in ("operator", "admin"):
        raise HTTPException(status_code=403, detail="Force-refreshing scrapers requires operator or admin role.")
    if SCRAPERS_OK:
        events = get_upcoming_events(city_slug, force=force)
    else:
        events = [{
            "name": "Bengaluru Tech Summit 2026", "type": "Conference", "attendance": 12000,
            "date": (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d"), "source": "mock",
            "demand_multiplier": 1.18, "city": "Bengaluru", "venue": "BIEC",
        }]
    return {
        "city": city_slug, "events": events, "count": len(events),
        "today_multiplier": get_demand_multiplier(city_slug) if SCRAPERS_OK else 1.0,
    }


@app.get("/api/news")
async def get_news_api(
    force: bool = False,
    current_user: Dict = Depends(require_roles("viewer", "operator", "admin")),
):
    if force and current_user["role"] not in ("operator", "admin"):
        raise HTTPException(status_code=403, detail="Force-refreshing news feeds requires operator or admin role.")
    alerts = get_transit_alerts(force=force) if SCRAPERS_OK else []
    if not alerts:
        alerts = [{
            "headline": "All systems operational", "level": "INFO", "category": "SYSTEM",
            "demand_delta": 0.0, "city": "Bengaluru", "actionable": "No action required.",
            "source": "mock", "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }]
    return {
        "alerts": alerts, "count": len(alerts),
        "highest_level": alerts[0]["level"] if alerts else "INFO",
        "fetched_at": datetime.now().strftime("%H:%M:%S IST"),
    }


@app.get("/api/live-fleet")
async def get_live_fleet(
    city: Optional[str] = Query(default=None, max_length=32),
    current_user: Dict = Depends(require_roles("viewer", "operator", "admin")),
):
    safe_city = None
    if city:
        city_slug = city.strip().lower()
        if city_slug not in ALLOWED_CITY_SLUGS:
            raise HTTPException(status_code=400, detail="Unsupported city parameter.")
        safe_city = city_slug
    positions = get_vehicle_positions(safe_city) if INTEGRATIONS_OK else _mock_positions()
    if safe_city:
        positions = [p for p in positions if p["city"].lower() == safe_city]
    summary = get_fleet_summary() if INTEGRATIONS_OK else {"total_vehicles": len(positions), "source": "mock"}
    return {
        "positions": positions[:50], "vehicles": positions[:50], "summary": summary,
        "fetched_at": datetime.now().strftime("%H:%M:%S IST"),
    }


# ─────────────────────────────────────────────────────────────
# ENTRY POINT (Debug & Reload Strictly OFF)
# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    _port = int(os.environ.get("PORT", FASTAPI_PORT))
    _host = os.environ.get("HOST", HOST)
    uvicorn.run(
        "fastapi_app:app",
        host=_host,
        port=_port,
        reload=False,
        server_header=False,
        log_level="info",
    )
