# GoldenPath API contracts (v1)

One source of truth for Person 1 (backend/data), Person 2 (prediction/routing/integration), Person 3 (frontend).
All JSON. Times are ISO-8601 UTC strings. Coordinates are `[lat, lon]`. Speeds km/h, distances metres, durations seconds.
Every response that carries traffic numbers has `data_source`: `"live" | "historical" | "simulated"` and `generated_at`.
The UI must show a visible badge when `data_source != "live"` or `stale == true`.

## 1. Person 1 → Person 2 (inputs the prediction service pulls)

Base URL from env `GP_BACKEND_URL`. If unset, the prediction service uses its built-in simulated feed (labelled `simulated`).

### `GET /api/traffic/observations?since=<iso>`
Processed BMTC-derived speeds, already map-matched to our segment IDs (see §4).
```json
{"generated_at": "...", "observations": [
  {"segment_id": "123-456-0", "timestamp": "...", "speed_kph": 18.5, "n_samples": 3}
]}
```

### `GET /api/weather/current`
```json
{"timestamp": "...", "rain_mm_h": 4.2, "temperature_c": 24.0, "source": "open-meteo"}
```

### `GET /api/vehicles`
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

### `GET /v1/route/{route_request_id}`
Re-evaluates the stored request against the latest data. Same body as `POST /v1/route` plus
`"changed": true|false, "previous_best_route_id": "..."`.

### `GET /v1/model/metrics`
`{"baseline": {"mae_kph": 0, "rmse_kph": 0}, "model": {...}, "trained_at": "...", "data_source": "..."}`

## 3. Refresh
- Frontend polls `/v1/heatmap` every 60 s and `/v1/route/{id}` every 30 s while a route is active, `/api/vehicles` every 5 s.
- `stale: true` when the newest traffic observation is older than 15 min.

## 4. Segment IDs
`segment_id = f"{u}-{v}-{key}"` from the OSMnx MultiDiGraph edge (OSM node ids). Stable as long as the same OSM extract is used.
Person 1 map-matches bus GPS pings to segments with `GET /v1/segments/nearest?lat=&lon=` (served by Person 2) or by loading `data/segments.geojson`.
