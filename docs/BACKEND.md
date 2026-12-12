# Backend (Person 1)

Person 1's backend: BMTC bus positions, weather, traffic processing, responder GPS, and status. API contract: [CONTRACTS.md](CONTRACTS.md) §1 and §5. Settings: [.env.example](../.env.example).

## Architecture

1. BMTC collector runs every `BMTC_POLL_S` (default 30 s) and writes `bus_observations`.
2. Weather collector runs every `WEATHER_POLL_S` (default 600 s) and writes `weather_records`.
3. Traffic processing runs every `PROCESS_POLL_S` (default 60 s), map-matches bus positions to segments and writes `segment_speeds`.
4. All tables live in SQLite (default) or PostgreSQL (`DATABASE_URL`), read and written through SQLAlchemy.
5. FastAPI (`backend.app:app`) serves the API. The prediction service pulls CONTRACTS §1 from it (`GP_BACKEND_URL`).

The collectors run as background tasks in the API process. `SCHEDULER=0` turns them off.

## Database schema

Defined in `backend/db.py`. Datetimes are UTC.

- `bus_observations`: id PK; bus_id, route_id, lat, lon, timestamp, halted, source (`live|mock`). Unique (bus_id, timestamp). Indexes: bus_id, route_id, timestamp.
- `segment_speeds`: id PK; segment_id, corridor_id, timestamp (bucket start), speed_kph, n_samples, source. Unique (segment_id, timestamp). Indexes: segment_id, corridor_id, timestamp.
- `weather_records`: id PK; timestamp, kind (`current|forecast`), rain_mm_h, temperature_c, precip_probability, fetched_at, source (`open-meteo|mock`). Unique (timestamp, kind). Index: timestamp.
- `users`: id PK; username (unique), password_hash, role (`responder|dispatcher|admin`), vehicle_id (FK vehicles), active, created_at.
- `sessions`: id PK; token_hash (unique, sha256 of the bearer token), user_id (FK users, indexed), expires_at.
- `vehicles`: vehicle_id PK; type, registration, status, sharing, lat, lon, heading, speed_kph, accuracy_m, updated_at.
- `location_updates`: id PK; vehicle_id (FK, indexed), user_id (FK), lat, lon, accuracy_m, heading, speed_kph, timestamp (device time, indexed), received_at.
- `source_status`: name PK (`bmtc|weather|traffic_processing`); last_attempt, last_success, last_error, records_last_run, mode.

There are no migrations. `init_db()` runs `create_all` at startup, which creates missing tables and never alters existing ones.

## Endpoints

Full request and response shapes are in CONTRACTS.md.

- §1, unauthenticated, for the prediction service: `GET /api/traffic/observations`, `GET /api/weather/current`.
- §1, dispatcher or admin: `GET /api/vehicles`.
- §1, responder bound to the vehicle: `POST /api/vehicles/{vehicle_id}/location`.
- §5 auth: `POST /api/auth/login`, `POST /api/auth/logout`.
- §5 vehicles: `POST /api/vehicles/{vehicle_id}/sharing`, `GET /api/vehicles/{vehicle_id}/history`.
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

```json
POST /api/auth/login
{"token": "...", "role": "responder", "vehicle_id": "AMB-01", "expires_at": "..."}
```

## Error codes

Every error body is `{"detail": "<message>"}`.

| Code | Meaning |
|------|---------|
| 400 | Bad input |
| 401 | Missing, invalid or expired token; bad login credentials |
| 403 | Wrong role, or vehicle not yours |
| 404 | Unknown id |
| 409 | Conflict |
| 422 | Validation error (includes a timestamp more than 5 min in the future) |
| 503 | Upstream feed unavailable (`/api/health` also returns 503 when the DB is unreachable) |

## Setup

PowerShell, from the repo root:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m backend.seed --demo
.venv\Scripts\python.exe -m uvicorn backend.app:app --port 8000
```

`--demo` creates three vehicles (AMB-01, AMB-02, FIRE-01) and four users (amb01, amb02, fire01, dispatcher). It prints each generated password once. Store them now: they are not shown again, and re-running `--demo` skips existing users. Create more users with `--user NAME --role R [--vehicle V]` (prompts for a password) or add vehicles with `--vehicle ID --type ambulance|fire`.

PostgreSQL: `psycopg` is not in `requirements.txt`. Install it, then set the URL before starting:

```powershell
.venv\Scripts\python.exe -m pip install "psycopg[binary]"
$env:DATABASE_URL="postgresql+psycopg://USER:PASSWORD@HOST:5432/goldenpath"
```

## HTTPS for phones

Browsers allow geolocation only on HTTPS or `localhost`. Phones on the demo need an HTTPS origin.

- Tunnel: `cloudflared tunnel --url http://localhost:8000` gives an HTTPS URL for the backend. Do the same for the frontend.
- Or serve uvicorn directly: `uvicorn backend.app:app --port 8000 --ssl-keyfile key.pem --ssl-certfile cert.pem`.
- Set `CORS_ORIGINS` to the frontend origin, for example `https://your-frontend.example`. The default only allows localhost.

## Data honesty

- BMTC has no official public API. The live path uses the unofficial open-bmtc spec (`BMTC_BASE_URL`). In our test environment that endpoint was unreachable (TLS handshake timeout), and it has not been verified against the real server.
- By default buses are MOCK (simulated). Every traffic response carries `source: "mock"` when any row is simulated, and the prediction service then reports `data_source: "simulated"`.
- Weather is real Open-Meteo data. When Open-Meteo fails, the backend falls back to mock data and labels it `mock`.

## Known limits

- No login rate limiting. Put the backend behind a proxy that rate-limits `/api/auth/login`.
- No migrations. Schema changes need a new database or manual SQL.
- SQLite allows a single writer. Use PostgreSQL if the collectors and API write concurrently under load.
