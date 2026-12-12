# GoldenPath

GoldenPath is emergency routing for Bengaluru. It predicts road speeds on the city's main roads, then finds fast routes for ambulances and fire vehicles, and shows dispatchers where traffic is congested. This repo is Person 2's prediction and routing engine, plus the integration contracts. Person 1's backend (BMTC data, weather, vehicle locations) and Person 3's frontend (dispatcher dashboard and responder page) plug in through [docs/CONTRACTS.md](docs/CONTRACTS.md).

## Layout

- `goldenpath/graph.py` - road graph from OSM (or a synthetic grid), segment IDs, flood-prone list
- `goldenpath/prediction.py` - simulated history, historical baseline, graph-aware gradient boosting model, evaluation
- `goldenpath/routing.py` - time-dependent ETA, candidate routes, flood avoidance
- `goldenpath/sources.py` - client for Person 1's backend (falls back to simulation)
- `goldenpath/service.py` - FastAPI prediction and routing service
- `mock_backend/` - stand-in for Person 1's backend, for integration testing only
- `tests/` - offline tests on a synthetic graph
- `docs/` - `CONTRACTS.md` (API contracts), `INTERNAL.md` (module interfaces)

## Setup

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The first run downloads Bengaluru's main-road network from OSM (about 2 minutes). It is cached to `data/bengaluru_drive.graphml` (about 10 MB, gitignored). Later runs load the cache. Set `GP_OFFLINE=1` to skip the download and use the synthetic grid.

## Run

Prediction service alone (simulated traffic):

```powershell
.venv\Scripts\python.exe -m uvicorn goldenpath.service:app --port 8001
```

With the mock Person 1 backend on port 8000:

```powershell
# terminal 1
.venv\Scripts\python.exe -m uvicorn mock_backend.app:app --port 8000
# terminal 2
$env:GP_BACKEND_URL="http://localhost:8000"
.venv\Scripts\python.exe -m uvicorn goldenpath.service:app --port 8001
```

Start order does not matter. With no usable backend history at startup, the model trains on simulated history (`/v1/model/metrics` says so). The service pulls live traffic every 60 s once the backend answers, and responses then say `data_source: "live"`.

## Backend (Person 1)

The backend (`backend/`) collects BMTC bus positions and weather, stores them, and serves the API in CONTRACTS.md §1 and §5. Full details: [docs/BACKEND.md](docs/BACKEND.md).

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m backend.seed --demo
.venv\Scripts\python.exe -m uvicorn backend.app:app --port 8000
```

`--demo` prints the generated passwords once. Store them. The `requirements.txt` file now includes `sqlalchemy`, which the backend requires.

Environment variables:

- `GP_BACKEND_URL` - Person 1 backend base URL. Unset means the simulated feed.
- `GP_OFFLINE=1` - use the synthetic graph, no OSM download.
- `GP_PREDICTION_URL` - mock backend only; where it finds the prediction service (default `http://localhost:8001`).
- `MOCK_RAIN_MM_H` - mock backend only; rainfall reported by the mock weather endpoint (default `0.0`).
- `MOCK_RESPONDER_TOKEN` - mock backend only; bearer token it accepts on responder location posts.

## Example calls

```powershell
curl.exe http://localhost:8001/v1/health
curl.exe "http://localhost:8001/v1/heatmap?horizon_min=30"
curl.exe -X POST http://localhost:8001/v1/route -H "Content-Type: application/json" -d "{\"origin\": [12.9756, 77.6050], \"destination\": [12.9293, 77.6182], \"vehicle_type\": \"ambulance\", \"alternatives\": 3, \"avoid_flood\": true}"
curl.exe http://localhost:8001/v1/route/<route_request_id>
curl.exe http://localhost:8001/v1/model/metrics
```

Origin is MG Road (12.9756, 77.6050). Destination is St John's Hospital (12.9293, 77.6182). Coordinates are `[lat, lon]`.

## Data honesty

- Every traffic response carries `data_source` (`live`, `historical` or `simulated`) and `stale`.
- Without `GP_BACKEND_URL`, all traffic is `simulated`. Nothing is real data.
- `stale` is true when the newest observation is over 15 minutes old.
- The dashboard must show a visible badge whenever `data_source != "live"` or `stale` is true.
- The flood-prone road list in `graph.py` is unverified. It comes from known waterlogging hotspots, not from a flood survey.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest tests -q
```

The tests run offline on a synthetic graph.

## Integration checklist

**Person 1 (backend)**, see CONTRACTS.md section 1:
- `GET /api/traffic/observations?since=` with map-matched segment IDs (section 4)
- `GET /api/weather/current`
- `GET /api/vehicles`
- `POST /api/vehicles/{vehicle_id}/location` with `Authorization: Bearer` auth
- Segment IDs must match `f"{u}-{v}-{key}"` from the same OSM extract, or be mapped via `GET /v1/segments/nearest`

**Person 3 (frontend)**, see CONTRACTS.md sections 2 and 3:
- Heatmap from `GET /v1/heatmap`, colours from `level` (green, yellow, orange, red, grey)
- Route request and comparison from `POST /v1/route`, re-check with `GET /v1/route/{id}`
- Polling: heatmap every 60 s, active route every 30 s, vehicles every 5 s
- Show the data-source and stale badge on every traffic view
- Responder page posts location to Person 1, not to this service

## Not yet done

- Live BMTC feed unverified (endpoint unreachable from test machine)
- Login rate limiting
- Person 3 dashboard and responder page
- GNN model (a graph-aware gradient boosting model is used instead)
- Auth on the prediction service
- CORS restriction (currently open)
