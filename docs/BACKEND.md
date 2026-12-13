# Backend (Person 1)

Person 1's backend: BMTC bus positions, weather, traffic processing, and status. It has no sign-in and no dispatcher API: the vehicle page talks to it only for weather. API contract: [CONTRACTS.md](CONTRACTS.md) §1 and §5. Settings: [.env.example](../.env.example).

## Architecture

1. BMTC collector runs every `BMTC_POLL_S` (default 30 s) and writes `bus_observations`.
2. Weather collector runs every `WEATHER_POLL_S` (default 600 s) and writes `weather_records`.
3. Traffic processing runs every `PROCESS_POLL_S` (default 60 s), map-matches bus positions to segments and writes `segment_speeds`. It also deletes raw bus positions older than 1 day, and speeds and weather older than 30 days (`db.prune`), so the database stays a fixed size.
4. All tables live in SQLite (default) or PostgreSQL (`DATABASE_URL`), read and written through SQLAlchemy.
5. FastAPI (`backend.app:app`) serves the API. The prediction service pulls CONTRACTS §1 from it (`GP_BACKEND_URL`).

The collectors run as background tasks in the API process. `SCHEDULER=0` turns them off.

## Database schema

Defined in `backend/db.py`. Datetimes are UTC.

- `bus_observations`: id PK; bus_id, route_id, lat, lon, timestamp, halted, source (`live|mock`). Unique (bus_id, timestamp). Indexes: bus_id, route_id, timestamp.
- `segment_speeds`: id PK; segment_id, corridor_id, timestamp (bucket start), speed_kph, n_samples, source. Unique (segment_id, timestamp). Indexes: segment_id, corridor_id, timestamp.
- `weather_records`: id PK; timestamp, kind (`current|forecast`), rain_mm_h, temperature_c, precip_probability, fetched_at, source (`open-meteo|mock`). Unique (timestamp, kind). Index: timestamp.
- `source_status`: name PK (`bmtc|weather|traffic_processing`); last_attempt, last_success, last_error, records_last_run, mode.

There are no migrations. `init_db()` runs `create_all` at startup, which creates missing tables and never alters existing ones. Databases made before sign-in was removed still hold `users`, `sessions`, `vehicles`, `location_updates`, `assignments` and `messages`; nothing reads them, and they can be dropped.

## Endpoints

Full request and response shapes are in CONTRACTS.md.

- §1, unauthenticated, for the prediction service: `GET /api/traffic/observations`, `GET /api/weather/current`, `POST /api/traffic/watch` (emergency route to look for buses along; held in memory for 10 minutes, so run one backend worker).
- §5 extras: `GET /api/traffic/corridors`, `GET /api/weather/forecast`.
- §5 status: `GET /api/health`, `GET /api/status`.

Sample responses (shapes from CONTRACTS.md):

```json
GET /api/traffic/observations
{"generated_at": "...", "source": "live|mock", "observations": [
  {"segment_id": "123-456-0", "timestamp": "...", "speed_kph": 18.5, "n_samples": 3}
]}
```

```json
GET /api/weather/current
{"timestamp": "...", "rain_mm_h": 4.2, "temperature_c": 24.0, "source": "open-meteo"}
```

## Error codes

Every error body is `{"detail": "<message>"}`.

| Code | Meaning |
|------|---------|
| 400 | Bad input |
| 404 | Unknown id |
| 409 | Conflict |
| 422 | Validation error |
| 429 | Too many watched routes |
| 503 | Upstream feed unavailable (`/api/health` also returns 503 when the DB is unreachable) |

## Setup

PowerShell, from the repo root:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m uvicorn backend.app:app --port 8000
```

PostgreSQL: `psycopg` is not in `requirements.txt`. Install it, then set the URL before starting:

```powershell
.venv\Scripts\python.exe -m pip install "psycopg[binary]"
$env:DATABASE_URL="postgresql+psycopg://USER:PASSWORD@HOST:5432/goldenpath"
```

## HTTPS for phones

Browsers allow geolocation only on HTTPS or `localhost`. Phones on the demo need an HTTPS origin.

- Tunnel: `cloudflared tunnel --url http://localhost:8000` gives an HTTPS URL for the backend. Do the same for the prediction service (8001) and the vehicle page (5173).
- Or serve uvicorn directly: `uvicorn backend.app:app --port 8000 --ssl-keyfile key.pem --ssl-certfile cert.pem`.
- Set `CORS_ORIGINS` to the frontend origin, for example `https://your-frontend.example`. The default only allows localhost.

## Data honesty

- BMTC has no official public API. The live path uses the Namma BMTC 2.0 (Chalo) "buses around you" endpoint from the unofficial spec at https://nimmbus.pages.dev/: set `BMTC_BASE_URL=https://geoquery.zophop.com`. Each poll asks for buses within 2 km of every corridor waypoint and of points every 2.5 km along each watched emergency route. Buses are identified by their fleet number (`_vehicleId`); route numbers are stored for reference only and never used to place a bus. The endpoint answers without auth, but at the time of testing (night) it returned no buses, so the bus fields have not been checked against a live response.
- When the live feed fails or returns no buses at all, the collector falls back to mock buses and labels them `mock`.
- By default buses are MOCK (simulated). Every traffic response carries `source: "mock"` when any row is simulated, and the prediction service then reports `data_source: "simulated"`.
- Weather is real Open-Meteo data. When Open-Meteo fails, the backend falls back to mock data and labels it `mock`.

## Known limits

- No migrations. Schema changes need a new database or manual SQL.
- SQLite allows a single writer. Use PostgreSQL if the collectors and API write concurrently under load.
