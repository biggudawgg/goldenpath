# Internal module interfaces (Person 2 engine, package `goldenpath/`)

Python 3.14, venv at `.venv` (run with `.venv\Scripts\python.exe`). Deps: networkx, osmnx, pandas, numpy, scikit-learn, fastapi, uvicorn, pydantic, pytest, httpx. No other deps.

## goldenpath/graph.py
- `build_graph(cache_path="data/bengaluru_drive.graphml", offline=False) -> nx.MultiDiGraph`
  OSMnx, Bengaluru (`"Bengaluru, Karnataka, India"`), drive network filtered to motorway/trunk/primary/secondary/tertiary (+ _link). Cached to graphml.
  If download fails or `offline=True` and no cache: `synthetic_graph()`; set `G.graph["source"] = "synthetic"` (else `"osm"`).
- `synthetic_graph(n=20, center=(12.9716, 77.5946)) -> nx.MultiDiGraph`: grid around central Bengaluru, same edge attrs. For tests and offline demo only.
- Every edge has: `segment_id: str` (`f"{u}-{v}-{key}"`), `length` (m, float), `free_flow_kph` (float, from maxspeed or highway-type default), `highway` (str), `coords` (list of [lat, lon]), `flood_prone` (bool).
  Every node has `y` (lat), `x` (lon).
- `segment_index(G) -> dict[str, tuple[u, v, key]]`
- `nearest_node(G, lat, lon) -> node` (no scikit-learn BallTree needed; numpy haversine over nodes is fine).
- `nearest_segment(G, lat, lon) -> str`
- `FLOOD_PRONE` : a short list of known Bengaluru flood-prone road names (e.g. Silk Board junction area, Hebbal, Bellandur ORR) matched against edge `name`; comment where the list comes from.

## goldenpath/prediction.py
- `simulate_history(G, days=14, step_min=15, seed=0) -> pd.DataFrame` columns `segment_id, timestamp (tz-aware UTC), speed_kph, n_samples, rain_mm_h`. Rush-hour dips (IST 8–11, 17–21), weekday effect, rain slowdown, spatially correlated congestion. Clearly simulated.
- `class HistoricalBaseline`: `fit(df)`, `predict(segment_ids, at: datetime) -> np.ndarray` (mean by segment × IST hour × weekday-flag, fallback segment mean, fallback free-flow).
- `class GraphPredictor`: graph-aware model (sklearn `HistGradientBoostingRegressor`). Features: segment's recent speed ratio, mean recent ratio of upstream/downstream neighbour segments, baseline ratio at target time, IST hour sin/cos, weekday flag, horizon_min, rain_mm_h, highway class code, data coverage (n_samples). Target: speed ratio (speed/free_flow) at t + horizon.
  - `fit(G, history_df)`; `predict(G, recent_df, now, horizon_min, rain_mm_h) -> pd.DataFrame` columns `segment_id, speed_kph, free_flow_kph, confidence (0..1), level`.
  - Segments without recent data still get a prediction from baseline with lower confidence.
- `evaluate(G, history_df, holdout_days=2) -> dict` → `{"baseline": {"mae_kph", "rmse_kph"}, "model": {...}, "n_test": int}`.
- `congestion_level(speed, free_flow, confidence) -> str` per the rule in CONTRACTS.md.

## goldenpath/routing.py
- `SpeedFn = Callable[[str, float], float]` — (segment_id, minutes_from_departure) → predicted kph.
- `travel_time_along(G, path_edges, speed_fn, rain_mm_h=0) -> (eta_s, per_segment_s)`; time-dependent: for each segment, look up speed at the vehicle's arrival minute. Rain factor applied only if speed_fn does not already include it (pass `rain_mm_h=0` then).
- `find_routes(G, origin_node, dest_node, speed_fn, k=3, avoid_flood=True) -> list[dict]` each dict: `segment_ids, coords, eta_s, distance_m, feasible, reasons`. Ranked by eta_s; `extra_time_s` vs best. Candidates by penalty method (re-run Dijkstra on current-speed weights after penalising used edges ×1.5), dedupe near-identical (>80% overlap). Then re-score every candidate time-dependently. Flood-prone edges get infinite weight when `avoid_flood` and rain ≥ 5 mm/h; if no route without them, return the route with `feasible=True` and a reason warning.
- `reference_route(G, o, d, speed_fn) -> dict` shortest-distance path scored with same ETA function.
- Emergency vehicles: allow up to +20% over predicted speed capped at free-flow (sirens), constant `EMERGENCY_SPEED_FACTOR = 1.2`.
