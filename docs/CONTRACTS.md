# GoldenPath API contracts (v1)

One source of truth for Person 1 (backend/data), Person 2 (prediction/routing/integration), Person 3 (frontend).
All JSON. Times are ISO-8601 UTC strings. Coordinates are `[lat, lon]`. Speeds km/h, distances metres, durations seconds.
Every response that carries traffic numbers has `data_source`: `"live" | "historical" | "simulated"` and `generated_at`.
The UI must show a visible badge when `data_source != "live"` or `stale == true`.

## 1. Person 1 → Person 2 (inputs the prediction service pulls)

Base URL from env `GP_BACKEND_URL`. If unset, the prediction service uses its built-in simulated feed (labelled `simulated`).

### `GET /api/traffic/observations?since=<iso>`
Processed BMTC-derived speeds, already map-matched to our segment IDs (see §4). `source` is `mock` if any row came from simulated buses; the prediction service then reports `data_source: "simulated"`.
```json
{"generated_at": "...", "source": "live|mock", "observations": [
  {"segment_id": "123-456-0", "timestamp": "...", "speed_kph": 18.5, "n_samples": 3}
]}
```

### `GET /api/weather/current`
```json
{"timestamp": "...", "rain_mm_h": 4.2, "temperature_c": 24.0, "source": "open-meteo"}
```

### `POST /api/traffic/watch` (prediction service → Person 1, after every `POST /v1/route` and `GET /v1/route/{id}`)
The best route's line. Person 1 also looks for live BMTC buses along it (identified by fleet number, e.g. `KA57F6034`, never by route number) for 10 minutes; re-posting extends it. Their fixes become observations on the route's segments.
```json
{"route_id": "r_ab12", "coords": [[12.97, 77.59], [12.96, 77.60]]}
```
→ `{"ok": true, "points": 5, "expires_at": "..."}`. 422 if a point is outside Bengaluru or the route is over ~50 km; 429 when 10 routes are already watched.

### `GET /api/vehicles` (auth: dispatcher or admin token; see §5)
```json
{"vehicles": [{"vehicle_id": "AMB-07", "type": "ambulance|fire", "lat": 12.97, "lon": 77.59,
               "heading": 90, "speed_kph": 32, "updated_at": "...", "status": "available|en_route|busy"}]}
```

### `POST /api/vehicles/{vehicle_id}/location` (responder phone → Person 1; auth: `Authorization: Bearer <token>`)
```json
{"lat": 12.97, "lon": 77.59, "accuracy_m": 8, "heading": 90, "speed_kph": 30, "timestamp": "..."}
```

## 2. Person 2 → Person 3 (prediction service, default `http://localhost:8001`)

### `GET /v1/health`
`{"status": "ok", "graph_source": "osm|synthetic", "nodes": 0, "edges": 0, "data_source": "...", "last_update": "..."}`

### `GET /v1/heatmap?horizon_min=0|15|30|45|60&bbox=s,w,n,e`
```json
{"generated_at": "...", "horizon_min": 0, "data_source": "simulated", "stale": false,
 "segments": [{"segment_id": "123-456-0", "coords": [[12.97,77.59],[12.98,77.60]],
               "speed_kph": 22.1, "free_flow_kph": 40, "level": "green|yellow|orange|red|grey",
               "confidence": 0.8, "timestamp": "..."}]}
```
Level rule (ratio = speed / free_flow): `>=0.75 green`, `>=0.5 yellow`, `>=0.3 orange`, else `red`; `confidence < 0.3` → `grey`.

### `POST /v1/route`
Request:
```json
{"origin": [12.97, 77.59], "destination": [12.93, 77.62], "depart_at": null,
 "vehicle_type": "ambulance", "alternatives": 3, "avoid_flood": true}
```
Response:
```json
{"route_request_id": "r_ab12", "generated_at": "...", "data_source": "simulated", "stale": false,
 "weather": {"rain_mm_h": 0.0},
 "best": <Route>, "alternatives": [<Route>...],
 "reference": {"label": "shortest distance", "eta_s": 0, "distance_m": 0},
 "time_saved_s": 0}
```
`Route`:
```json
{"route_id": "r_ab12_0", "rank": 0, "eta_s": 540, "distance_m": 6200, "extra_time_s": 0,
 "feasible": true, "segment_ids": ["..."], "coords": [[lat,lon], ...],
 "reasons": ["Avoids red congestion on ...", "..."]}
```

### `GET /v1/route/{route_request_id}?from_lat=&from_lon=`
Re-evaluates the stored request against the latest data. Same body as `POST /v1/route` plus
`"changed": true|false, "previous_best_route_id": "..."`.
Optional `from_lat`/`from_lon` (both or neither): re-plan from the vehicle's current position; the request keeps its id. `changed` is false while the new best route is just the rest of the previous one.

### `GET /v1/model/metrics`
`{"baseline": {"mae_kph": 0, "rmse_kph": 0}, "model": {...}, "trained_at": "...", "data_source": "..."}`

## 3. Refresh
- Frontend polls `/v1/heatmap` every 60 s and `/v1/route/{id}` every 30 s while a route is active, `/api/vehicles` every 5 s.
- `stale: true` when the newest traffic observation is older than 15 min.

## 4. Segment IDs
`segment_id = f"{u}-{v}-{key}"` from the OSMnx MultiDiGraph edge (OSM node ids). Stable as long as the same OSM extract is used.
Person 1 map-matches bus GPS pings to segments with `GET /v1/segments/nearest?lat=&lon=` (served by Person 2) or by loading `data/segments.geojson`.

## 5. Person 1 backend — auth, responders, status (default `http://localhost:8000`)

Errors everywhere: `{"detail": "<message>"}` with 400 bad input, 401 missing/invalid/expired token, 403 wrong role or vehicle not yours, 404 unknown id, 409 conflict, 422 validation, 503 upstream feed unavailable.
Auth: `Authorization: Bearer <token>`; tokens are opaque, expire after `TOKEN_TTL_H` hours. Roles: `responder`, `dispatcher`, `admin`.
§1 `GET /api/traffic/observations` and `GET /api/weather/current` are unauthenticated (pulled by the prediction service on the internal network).

### Auth
Users and vehicles are created with `python -m backend.seed` (no admin API). A responder account is bound to one vehicle (the crew shares it).
- `POST /api/auth/login` `{"username","password"}` → `{"token","role","vehicle_id"|null,"expires_at"}`; 401 on bad credentials (same message for unknown user and wrong password).
- `POST /api/auth/logout` → `{"ok": true}`

### Vehicles
- `GET /api/vehicles` (dispatcher/admin) → `{"vehicles":[<Vehicle>]}` where
  `<Vehicle>` = §1 shape + `"registration","sharing": bool,"stale": bool,"location_age_s": number|null`.
  `stale` = sharing but no update for `STALE_LOCATION_S` (default 60 s). `status` reads `offline` when not sharing.
- `POST /api/vehicles/{vehicle_id}/location` (the responder bound to that vehicle) — body as §1, plus optional `"status"`. Marks the vehicle sharing. 403 if not their vehicle. 422 if the timestamp is > 5 min in the future. → `{"ok": true}`
- `POST /api/vehicles/{vehicle_id}/sharing` (same responder) `{"sharing": false}` → stops sharing (status `offline`). → `{"ok": true}`
- `GET /api/vehicles/{vehicle_id}/history?since=<iso>&limit=500` (dispatcher/admin) → `{"vehicle_id","points":[{"lat","lon","timestamp","speed_kph","heading","accuracy_m"}]}` oldest first.

### Jobs and messages
"Crew or dispatch" = the responder bound to that vehicle, or any dispatcher/admin. Others get 403.
- `POST /api/vehicles/{vehicle_id}/assignment` (dispatcher/admin) `{"destination": [lat, lon], "label": "St John's Hospital", "note": "..."?}` → `{"ok": true, "assignment_id": 1}`. Replaces the vehicle's active job.
- `GET /api/vehicles/{vehicle_id}/assignment` (crew or dispatch) → `{"assignment": {"assignment_id","destination","label","note","created_at"} | null}`
- `POST /api/vehicles/{vehicle_id}/assignment/clear` (crew or dispatch) → `{"ok": true}` (the crew clears it on arrival).
- `GET /api/vehicles/{vehicle_id}/messages?since_id=0` (crew or dispatch) → `{"vehicle_id","messages":[{"id","from","role","body","created_at"}]}`, newest 100, oldest first.
- `POST /api/vehicles/{vehicle_id}/messages` (crew or dispatch) `{"body": "..."}` (1–500 chars) → `{"ok": true, "id": 7}`

### Traffic and weather extras (unauthenticated)
- `GET /api/traffic/corridors` → `{"generated_at","corridors":[{"corridor_id","name","speed_kph"|null,"n_samples","n_buses","updated_at"|null,"source"}]}` (latest 15-min bucket per corridor).
- `GET /api/weather/forecast?hours=6` → `{"source","fetched_at","hours":[{"timestamp","rain_mm_h","precip_probability","temperature_c"}]}`
- `source` is `"live"`/`"open-meteo"` for real data and `"mock"` for simulated fallbacks. The UI badges `mock`.

### Status
- `GET /api/health` → `{"status":"ok","db":"ok"}` (503 if DB unreachable)
- `GET /api/status` → `{"generated_at","sources":{"bmtc":<S>,"weather":<S>,"traffic_processing":<S>}}`, `<S>` = `{"last_success","last_attempt","last_error","records_last_run","mode":"live|mock","fresh": bool}`; fresh = last_success within 3× its poll interval.
