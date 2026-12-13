# GoldenPath API contracts (v1)

One source of truth for Person 1 (backend/data), Person 2 (prediction/routing/integration), Person 3 (vehicle page).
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
Only the prediction service may call it: header `X-Service-Key: <GP_SERVICE_KEY>` (403 otherwise; with no key configured, only same-machine callers).
→ `{"ok": true, "points": 5, "expires_at": "..."}`. 422 if a point is outside Bengaluru or the route is over ~50 km. At most 10 routes are watched; a new one replaces the one that expires first.

## 2. Person 2 → Person 3 (prediction service, default `http://localhost:8001`)

### `GET /v1/health`
`{"status": "ok", "graph_source": "osm|synthetic", "nodes": 0, "edges": 0, "data_source": "...", "last_update": "..."}`

### `GET /v1/heatmap?horizon_min=0|15|30|45|60&bbox=s,w,n,e&hide_grey=false`
```json
{"generated_at": "...", "horizon_min": 0, "data_source": "simulated", "stale": false,
 "segments": [{"segment_id": "123-456-0", "coords": [[12.97,77.59],[12.98,77.60]],
               "speed_kph": 22.1, "free_flow_kph": 40, "level": "green|yellow|orange|red|grey",
               "confidence": 0.8, "timestamp": "..."}]}
```
Level rule (ratio = speed / free_flow): `>=0.75 green`, `>=0.5 yellow`, `>=0.3 orange`, else `red`; `confidence < 0.3` → `grey`. `hide_grey=true` leaves grey segments out (the vehicle page uses it; most roads are grey without live data).

### `POST /v1/route`
Request:
```json
{"origin": [12.97, 77.59], "destination": [12.93, 77.62], "depart_at": null,
 "vehicle_type": "ambulance", "alternatives": 3, "avoid_flood": true}
```
Response:
```json
{"route_request_id": "r_ab12", "generated_at": "...", "data_source": "simulated", "stale": false,
 "weather": {"rain_mm_h": 0.0}, "destination_road": "Sarjapura Road",
 "best": <Route>, "alternatives": [<Route>...],
 "reference": {"label": "shortest distance", "eta_s": 0, "distance_m": 0},
 "time_saved_s": 0}
```
`Route`:
```json
{"route_id": "r_ab12_0", "rank": 0, "eta_s": 540, "distance_m": 6200, "extra_time_s": 0,
 "signals": 4, "level_crossings": 0,
 "feasible": true, "segment_ids": ["..."], "coords": [[lat,lon], ...],
 "reasons": ["Avoids red congestion on ...", "..."]}
```

`signals` and `level_crossings` count OSM traffic signals and railway level crossings on the route. `eta_s` adds an expected delay for each (10 s and 45 s): those delays are assumptions, not measurements.

`destination_road` is the OSM name of the road the best route arrives on, or `null` if unnamed. A start or destination more than 5 km from the nearest mapped road gets 422 (outside coverage).

### `GET /v1/route/{route_request_id}?from_lat=&from_lon=`
Re-evaluates the stored request against the latest data. Same body as `POST /v1/route` plus
`"changed": true|false, "previous_best_route_id": "..."`.
Optional `from_lat`/`from_lon` (both or neither): re-plan from the vehicle's current position; the request keeps its id. `changed` is false while the new best route is just the rest of the previous one.

### `GET /v1/hospitals?lat=&lon=&needs=emergency,trauma&limit=20`
Hospitals sorted by predicted travel time (`eta_s`, same costs as routing) from `lat,lon`. `needs` keeps only hospitals where every listed facility (`emergency`, `trauma`, `cardiac`, `stroke`, `burns`, `paediatric`, `maternity`) or scheme (`pmjay`) is available, verified or unverified. 422 for an unknown need or a start outside coverage. Hospitals over an hour away are left out.
```json
{"generated_at": "...", "data_source": "...", "stale": false,
 "facilities": {"trauma": "Trauma unit", ...}, "schemes": {"pmjay": "Accepts PM-JAY (Ayushman Bharat)"},
 "hospitals": [{"id": "way-123", "name": "...", "lat": 12.97, "lon": 77.6, "address": "..."|null, "website": ...,
   "operator_type": "private"|null, "beds_total": null, "osm_specialities": ["cardiology"],
   "facilities": {"trauma": <Fact>, ...}, "schemes": {"pmjay": <Fact>},
   "entrance": {"lat", "lon", "status", "source", "checked_on", "checked_by"}|null,
   "phone": {"number", "status", "source", "checked_on"}|null,
   "destination": [lat, lon], "eta_s": 174.2, "verified_count": 0}]}
```
`<Fact>` = `{"available": true|false|null, "status": "verified"|"unverified"|"unknown", "source", "checked_on", "checked_by"}`. `destination` is the entrance if known, else the hospital's position: route there. See docs/HOSPITALS.md for the sources.

### `GET /v1/hospitals/{id}?lat=&lon=`
`{..., "hospital": <same record>}`; `eta_s` only with `lat`/`lon`. 404 unknown id.

### `GET /v1/model/metrics`
`{"baseline": {"mae_kph": 0, "rmse_kph": 0}, "model": {...}, "trained_at": "...", "data_source": "..."}`

## 3. Refresh
- The vehicle page polls `/v1/heatmap` every 60 s while the traffic layer is on, and `/v1/route/{id}` every 30 s while a trip is set.
- `stale: true` when the newest traffic observation is older than 15 min.

## 4. Segment IDs
`segment_id = f"{u}-{v}-{key}"` from the OSMnx MultiDiGraph edge (OSM node ids). Stable as long as the same OSM extract is used.
Person 1 map-matches bus GPS pings to segments with `GET /v1/segments/nearest?lat=&lon=` (served by Person 2) or by loading `data/segments.geojson`.

## 5. Person 1 backend — extras and status (default `http://localhost:8000`)

Errors everywhere: `{"detail": "<message>"}` with 400 bad input, 404 unknown id, 422 validation, 503 upstream feed unavailable.
There is no sign-in and no dispatcher API. The vehicle page is used without an account: the crew picks its own destination, and its GPS position stays on the phone (only the route's start point goes to the prediction service).

### Traffic and weather extras
- `GET /api/traffic/corridors` → `{"generated_at","corridors":[{"corridor_id","name","speed_kph"|null,"n_samples","n_buses","updated_at"|null,"source"}]}` (latest 15-min bucket per corridor).
- `GET /api/weather/forecast?hours=6` → `{"source","fetched_at","hours":[{"timestamp","rain_mm_h","precip_probability","temperature_c"}]}`
- `source` is `"live"`/`"open-meteo"` for real data and `"mock"` for simulated fallbacks. The UI badges `mock`.

### Status
- `GET /api/health` → `{"status":"ok","db":"ok"}` (503 if DB unreachable)
- `GET /api/status` → `{"generated_at","sources":{"bmtc":<S>,"weather":<S>,"traffic_processing":<S>}}`, `<S>` = `{"last_success","last_attempt","last_error","records_last_run","mode":"live|mock","fresh": bool}`; fresh = last_success within 3× its poll interval.
