-- ════════════════════════════════════════════════════════
-- NATIPS — Database Schema
-- PostgreSQL 15 + PostGIS + TimescaleDB
--
-- Setup:
--   CREATE DATABASE natips;
--   \c natips
--   CREATE EXTENSION postgis;
--   CREATE EXTENSION timescaledb;
--   \i database/schema.sql
-- ════════════════════════════════════════════════════════

-- ─────────────────────────────────────────────────────────
-- ORGANISATIONS
-- ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS transport_operators (
    operator_id     SERIAL PRIMARY KEY,
    name            VARCHAR(100) NOT NULL,
    city            VARCHAR(100) NOT NULL,
    state           VARCHAR(100),
    mode            VARCHAR(20) CHECK (mode IN ('Metro','Bus','Rail','Ferry')),
    fleet_size      INTEGER DEFAULT 0,
    location        GEOMETRY(Point, 4326),   -- PostGIS point (lng, lat)
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

-- Seed major operators
INSERT INTO transport_operators (name, city, state, mode, fleet_size, location) VALUES
    ('DMRC',        'Delhi',     'Delhi',       'Metro', 285,  ST_SetSRID(ST_MakePoint(77.1025, 28.7041), 4326)),
    ('Namma Metro', 'Bengaluru', 'Karnataka',   'Metro', 156,  ST_SetSRID(ST_MakePoint(77.5946, 12.9716), 4326)),
    ('MMRC',        'Mumbai',    'Maharashtra', 'Metro', 134,  ST_SetSRID(ST_MakePoint(72.8777, 19.0760), 4326)),
    ('CMRL',        'Chennai',   'Tamil Nadu',  'Metro',  64,  ST_SetSRID(ST_MakePoint(80.2707, 13.0827), 4326)),
    ('BMTC',        'Bengaluru', 'Karnataka',   'Bus',  6000,  ST_SetSRID(ST_MakePoint(77.5946, 12.9716), 4326)),
    ('KSRTC',       'Bengaluru', 'Karnataka',   'Bus',  8500,  ST_SetSRID(ST_MakePoint(75.7139, 15.3173), 4326)),
    ('BEST',        'Mumbai',    'Maharashtra', 'Bus',  3400,  ST_SetSRID(ST_MakePoint(72.8777, 19.0760), 4326)),
    ('TSRTC',       'Hyderabad', 'Telangana',   'Bus',  5000,  ST_SetSRID(ST_MakePoint(78.4867, 17.3850), 4326)),
    ('DTC',         'Delhi',     'Delhi',       'Bus', 11000,  ST_SetSRID(ST_MakePoint(77.1025, 28.7041), 4326));

-- ─────────────────────────────────────────────────────────
-- STATIONS & STOPS
-- ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS stations (
    station_id      SERIAL PRIMARY KEY,
    operator_id     INTEGER REFERENCES transport_operators(operator_id),
    name            VARCHAR(200) NOT NULL,
    code            VARCHAR(20),
    mode            VARCHAR(20),
    location        GEOMETRY(Point, 4326),
    zone            INTEGER DEFAULT 1,
    interchange     BOOLEAN DEFAULT FALSE,
    daily_capacity  INTEGER DEFAULT 50000,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

-- Spatial index for fast geo-queries
CREATE INDEX IF NOT EXISTS idx_stations_location ON stations USING GIST (location);

-- ─────────────────────────────────────────────────────────
-- LIVE VEHICLE POSITIONS  (real-time GTFS-RT sink)
-- ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS live_vehicles (
    vehicle_id      VARCHAR(50) PRIMARY KEY,
    operator_id     INTEGER REFERENCES transport_operators(operator_id),
    trip_id         VARCHAR(100),
    route_id        VARCHAR(100),
    vehicle_type    VARCHAR(20),
    location        GEOMETRY(Point, 4326),
    speed_kmh       NUMERIC(5,1),
    heading         SMALLINT,
    occupancy       VARCHAR(20),   -- LOW / MEDIUM / HIGH / FULL
    status          VARCHAR(20) DEFAULT 'RUNNING',
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_vehicles_location ON live_vehicles USING GIST (location);
CREATE INDEX IF NOT EXISTS idx_vehicles_updated ON live_vehicles (updated_at DESC);

-- Function to upsert vehicle positions (called by GTFS-RT processor)
CREATE OR REPLACE FUNCTION upsert_vehicle(
    p_vehicle_id    VARCHAR,
    p_operator_id   INTEGER,
    p_lat           DOUBLE PRECISION,
    p_lng           DOUBLE PRECISION,
    p_speed         NUMERIC,
    p_heading       SMALLINT,
    p_occupancy     VARCHAR,
    p_status        VARCHAR
) RETURNS VOID AS $$
BEGIN
    INSERT INTO live_vehicles (vehicle_id, operator_id, location, speed_kmh, heading, occupancy, status, updated_at)
    VALUES (p_vehicle_id, p_operator_id,
            ST_SetSRID(ST_MakePoint(p_lng, p_lat), 4326),
            p_speed, p_heading, p_occupancy, p_status, NOW())
    ON CONFLICT (vehicle_id) DO UPDATE SET
        location   = EXCLUDED.location,
        speed_kmh  = EXCLUDED.speed_kmh,
        heading    = EXCLUDED.heading,
        occupancy  = EXCLUDED.occupancy,
        status     = EXCLUDED.status,
        updated_at = NOW();
END;
$$ LANGUAGE plpgsql;

-- ─────────────────────────────────────────────────────────
-- RIDERSHIP LOG  (TimescaleDB hyper-table for time-series)
-- ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS ridership_log (
    logged_at       TIMESTAMPTZ NOT NULL,
    operator_id     INTEGER REFERENCES transport_operators(operator_id),
    station_id      INTEGER REFERENCES stations(station_id),
    direction       VARCHAR(10) CHECK (direction IN ('IN','OUT','THROUGH')),
    count           INTEGER NOT NULL DEFAULT 0,
    mode            VARCHAR(20),
    source          VARCHAR(30) DEFAULT 'AFC'  -- AFC gate / manual / IoT sensor
);

-- Convert to TimescaleDB hyper-table (time-series optimised storage)
SELECT create_hypertable('ridership_log', 'logged_at', if_not_exists => TRUE);

-- Indexes for common queries
CREATE INDEX IF NOT EXISTS idx_ridership_operator ON ridership_log (operator_id, logged_at DESC);
CREATE INDEX IF NOT EXISTS idx_ridership_station  ON ridership_log (station_id,  logged_at DESC);

-- ─────────────────────────────────────────────────────────
-- DEMAND FORECASTS  (ML model output store)
-- ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS demand_forecasts (
    forecast_id     SERIAL PRIMARY KEY,
    generated_at    TIMESTAMPTZ DEFAULT NOW(),
    forecast_for    DATE NOT NULL,
    operator_id     INTEGER REFERENCES transport_operators(operator_id),
    model_name      VARCHAR(100),
    subway_forecast INTEGER,
    bus_forecast    INTEGER,
    demand_level    VARCHAR(20),
    confidence      NUMERIC(4,3),
    features_json   JSONB
);

-- ─────────────────────────────────────────────────────────
-- EVENTS  (scraped from BookMyShow / Google News)
-- ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS events (
    event_id        SERIAL PRIMARY KEY,
    name            VARCHAR(300) NOT NULL,
    event_type      VARCHAR(50),
    venue           VARCHAR(200),
    location        GEOMETRY(Point, 4326),
    city            VARCHAR(100),
    event_date      DATE,
    start_time      TIME,
    end_time        TIME,
    expected_attendance INTEGER,
    demand_multiplier   NUMERIC(4,3) DEFAULT 1.00,
    source          VARCHAR(50),
    scraped_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_events_date     ON events (event_date);
CREATE INDEX IF NOT EXISTS idx_events_location ON events USING GIST (location);

-- ─────────────────────────────────────────────────────────
-- NEWS ALERTS  (scraper output)
-- ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS news_alerts (
    alert_id        SERIAL PRIMARY KEY,
    headline        TEXT NOT NULL,
    summary         TEXT,
    level           VARCHAR(20) CHECK (level IN ('CRITICAL','HIGH','MEDIUM','LOW','INFO')),
    category        VARCHAR(30),
    city            VARCHAR(100),
    demand_delta    NUMERIC(5,3) DEFAULT 0.0,
    actionable      TEXT,
    source_url      TEXT,
    source          VARCHAR(50),
    published_at    TIMESTAMPTZ,
    scraped_at      TIMESTAMPTZ DEFAULT NOW()
);

-- ─────────────────────────────────────────────────────────
-- WEATHER LOG  (OpenWeatherMap history)
-- ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS weather_log (
    logged_at       TIMESTAMPTZ NOT NULL,
    city            VARCHAR(100),
    condition       VARCHAR(100),
    temperature_c   NUMERIC(4,1),
    humidity_pct    SMALLINT,
    wind_kmh        NUMERIC(5,1),
    demand_factor   NUMERIC(4,3) DEFAULT 1.0,
    imd_alert       TEXT,
    source          VARCHAR(30)
);

SELECT create_hypertable('weather_log', 'logged_at', if_not_exists => TRUE);

-- ─────────────────────────────────────────────────────────
-- CARBON ANALYTICS  (daily summary)
-- ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS carbon_log (
    log_date        DATE PRIMARY KEY,
    operator_id     INTEGER REFERENCES transport_operators(operator_id),
    subway_riders   INTEGER,
    bus_riders      INTEGER,
    co2_saved_kg    NUMERIC(12,2),
    co2_transit_kg  NUMERIC(12,2),
    co2_car_kg      NUMERIC(12,2),
    trees_equivalent NUMERIC(10,1)
);

-- ─────────────────────────────────────────────────────────
-- USEFUL VIEWS
-- ─────────────────────────────────────────────────────────

-- Today's hourly ridership by operator
CREATE OR REPLACE VIEW vw_today_ridership AS
    SELECT
        operator_id,
        date_trunc('hour', logged_at) AS hour,
        SUM(count) AS total_riders,
        mode
    FROM ridership_log
    WHERE logged_at >= NOW() - INTERVAL '24 hours'
    GROUP BY operator_id, hour, mode
    ORDER BY hour DESC;

-- Vehicles currently online (updated in last 5 minutes)
CREATE OR REPLACE VIEW vw_active_fleet AS
    SELECT
        v.vehicle_id,
        o.name AS operator,
        v.vehicle_type,
        ST_Y(v.location) AS lat,
        ST_X(v.location) AS lng,
        v.speed_kmh,
        v.occupancy,
        v.updated_at
    FROM live_vehicles v
    JOIN transport_operators o ON o.operator_id = v.operator_id
    WHERE v.updated_at > NOW() - INTERVAL '5 minutes';

-- Upcoming events in next 48 hours
CREATE OR REPLACE VIEW vw_upcoming_events AS
    SELECT * FROM events
    WHERE event_date BETWEEN CURRENT_DATE AND CURRENT_DATE + INTERVAL '2 days'
    ORDER BY expected_attendance DESC;

-- ─────────────────────────────────────────────────────────
-- SECURITY TABLES (Users, RBAC & Audit Logging)
-- ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS users (
    user_id               SERIAL PRIMARY KEY,
    username              VARCHAR(64) NOT NULL UNIQUE,
    full_name             VARCHAR(120) NOT NULL,
    role                  VARCHAR(20) NOT NULL CHECK (role IN ('admin', 'operator', 'viewer')),
    password_hash         TEXT NOT NULL CHECK (char_length(password_hash) >= 59),
    is_active             BOOLEAN NOT NULL DEFAULT TRUE,
    failed_login_attempts SMALLINT NOT NULL DEFAULT 0,
    locked_until          TIMESTAMPTZ DEFAULT NULL,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_login            TIMESTAMPTZ DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    audit_id    BIGSERIAL PRIMARY KEY,
    logged_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    username    VARCHAR(64) NOT NULL,
    role        VARCHAR(24) NOT NULL,
    action      VARCHAR(64) NOT NULL,
    endpoint    VARCHAR(128) NOT NULL,
    ip_address  INET,
    status_code SMALLINT NOT NULL,
    details     TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_audit_logged_at ON audit_logs (logged_at DESC);

-- ─────────────────────────────────────────────────────────
-- ROLES & LEAST-PRIVILEGE GRANTS
-- ─────────────────────────────────────────────────────────
REVOKE ALL ON SCHEMA public FROM PUBLIC;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'natips_reader') THEN
        CREATE ROLE natips_reader;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'natips_operator') THEN
        CREATE ROLE natips_operator;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'natips_admin') THEN
        CREATE ROLE natips_admin;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO natips_reader, natips_operator, natips_admin;
-- Readers get strictly read-only access to non-sensitive analytics tables (NO users/audit_logs)
GRANT SELECT ON transport_operators, stations, live_vehicles, ridership_log,
                demand_forecasts, events, news_alerts, weather_log, carbon_log TO natips_reader;
-- Operators can update operational telemetry tables (NO users table access)
GRANT SELECT, INSERT, UPDATE ON live_vehicles, ridership_log, news_alerts, weather_log, carbon_log TO natips_operator;
-- Only admins can manage users and inspect audit_logs
GRANT SELECT, INSERT, UPDATE, DELETE ON users TO natips_admin;
GRANT SELECT, INSERT ON audit_logs TO natips_admin;
