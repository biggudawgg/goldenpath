# GoldenPath

**Emergency routing for ambulance and fire crews in Bengaluru.** GoldenPath predicts traffic on the city's main roads, finds the fastest route for an emergency vehicle, and helps the crew choose a hospital: the nearest emergency department, or the one equipped for the patient's condition.

It is a phone web app for the crew. There is no sign-in and no dispatcher.

<p align="center">
  <a href="docs/media/demo.mp4"><img src="docs/media/map.png" width="160" alt="Route preview on the map"></a>
  <img src="docs/media/route.png" width="160" alt="Why this route: reasons, signals and level crossings">
  <img src="docs/media/patient.png" width="160" alt="Patient recorded: closest emergency department and best-equipped hospital">
  <img src="docs/media/hospital.png" width="160" alt="Hospital information panel">
  <img src="docs/media/trip.png" width="160" alt="Hospital trip carrying the patient record">
  <img src="docs/media/hospitals.png" width="160" alt="Hospitals sorted by predicted travel time">
</p>

▶ **[Watch the 80-second demo](docs/media/demo.mp4)**. It was recorded in Chrome. The GPS position (MG Road) and the speech input are simulated, and the traffic feed is simulated because no live bus data was available.

---

## Features

**Routing**
- Fastest predicted route with alternatives, re-checked every 30 s from the vehicle's position. The crew is told when a faster route appears.
- The trip preview fits the whole route on screen. Dashed lines join the main-road route to the vehicle and to the destination.
- The ETA accounts for predicted congestion, rain, traffic signals and railway level crossings. Flood-prone roads are avoided while it rains.
- A traffic layer shows predicted congestion. Roads with too little data are hidden rather than guessed.
- Hold-to-confirm buttons for "start" and "arrived", so a bump while driving can't trigger them.

**Hospitals**
- Hospitals sorted by predicted travel time from the vehicle, shown as a list and as map pins.
- Filters for the facility needed: 24×7 emergency, trauma, cath lab, stroke-ready, burns, children's emergency, maternity emergency, PM-JAY.
- Each hospital's panel shows every facility as one of:
  - **verified:** a person checked it; the panel shows who, how and when;
  - **listed on OpenStreetMap:** not verified;
  - **not checked.**
- The panel also has the emergency entrance, a Call button and Route here.
- Routes go to the verified emergency entrance when one is known.

**Patient**
- At a pickup, the crew describes the patient by voice (English, Hindi or Kannada) or by typing.
- Keyword rules on the phone turn the description into what the hospital needs (chest pain → cath lab, accident → trauma unit, and so on). They ignore negations and show which words matched. The crew can correct every one.
- Both options, every time: the **closest emergency department**, and the **best equipped** hospital for the patient's needs. Hospitals are ranked by evidence: verified by a person, then listed on OpenStreetMap, then a related speciality (e.g. "cardiology" for a heart attack). Each option says which kind of evidence it has and flags anything unconfirmed: "call ahead". **The crew decides.**
- The recorded conditions go with the hospital trip ("Patient: Heart attack / chest pain" on the trip card). They are kept in memory only and cleared at handover.

**Works in the field**
- With no signal, the app, map areas already viewed and the last hospital list keep working, clearly labelled. A trip shows the straight-line distance and direction instead of a route.
- Can be installed to the phone's home screen. The screen stays awake during a trip.
- Without GPS (for example on a laptop), hospitals are measured from the centre of the map, and the page says so.

## How it works

```mermaid
flowchart LR
  phone["Vehicle page<br/>(phone browser)"] -- HTTPS --> caddy["Caddy<br/>TLS, headers"]
  caddy -- "/v1" --> predict["Prediction service<br/>goldenpath/"]
  caddy -- "/api" --> backend["Backend<br/>backend/"]
  predict -- "traffic, weather" --> backend
  backend --- bmtc["BMTC bus positions<br/>(unofficial API)"]
  backend --- meteo["Open-Meteo weather"]
  predict --- osm["OpenStreetMap<br/>roads, hospitals,<br/>level crossings"]
  predict --- verified["data/hospitals_verified.json<br/>(checked by people)"]
```

| Part | Role |
|---|---|
| `responder/` | The vehicle page: React, Vite, MapLibre. It holds GPS, the trip, the voice description and the offline cache. |
| `goldenpath/` | Prediction service (FastAPI). It holds the road graph (OSM, main roads), the traffic model (gradient boosting over each road and its neighbours, against a historical baseline), time-dependent routing and the hospital list. |
| `backend/` | Data collection (FastAPI + SQLAlchemy). It collects bus positions and weather, map-matches bus positions to road speeds, and prunes old data. |
| `deploy/Caddyfile` | One HTTPS address for everything, with security headers. |

## Quick start

Requirements: Python 3.14, Node.js 24, Windows PowerShell (the commands translate directly to other shells).

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
cd responder; npm install; cd ..
```

Run the three parts, each in its own terminal:

```powershell
# 1. backend: collects bus positions and weather (port 8000)
.venv\Scripts\python.exe -m uvicorn backend.app:app --port 8000

# 2. prediction and routing service (port 8001)
$env:GP_BACKEND_URL = "http://127.0.0.1:8000"
.venv\Scripts\python.exe -m uvicorn goldenpath.service:app --port 8001

# 3. the vehicle page (http://localhost:5173)
cd responder; npm run dev
```

The first start downloads Bengaluru's main-road network, hospitals and level crossings from OpenStreetMap, which takes a few minutes. They are cached in `data/` for later starts. Set `GP_OFFLINE=1` to use a small synthetic road grid instead. Without `GP_BACKEND_URL`, the prediction service uses a simulated traffic feed.

On Windows, use `127.0.0.1` rather than `localhost` in `GP_BACKEND_URL`: `localhost` tries IPv6 first and adds about 2 s to every call.

## Deployment

Phones share GPS and the microphone only with HTTPS sites. [docs/DEPLOY.md](docs/DEPLOY.md) covers Caddy (automatic certificates, one address for the page and both APIs), a Cloudflare tunnel for demos without a domain, and offline behaviour.

| Setting | Purpose |
|---|---|
| `GP_BACKEND_URL` | Where the prediction service finds the backend. Unset: simulated traffic. |
| `GP_SERVICE_KEY` | Shared secret between the two services. Required in production. |
| `GP_CORS_ORIGINS`, `CORS_ORIGINS` | Browser origins allowed to call the prediction service and the backend. |
| `GP_RATE_PER_MIN`, `GP_RATE_BURST` | Rate limit per client IP (default 240/min, burst 60). |
| `BMTC_BASE_URL`, `BMTC_MODE`, `WEATHER_MODE` | Live data sources, with labelled simulated fallbacks. |
| `VITE_BACKEND_URL`, `VITE_PREDICTION_URL` | Where the page finds the services. Empty when served behind Caddy. |

All settings, with defaults: [.env.example](.env.example).

## Data and honesty

GoldenPath tells the crew how far to trust what it shows:

- Every traffic answer carries `data_source` (`live`, `historical` or `simulated`) and `stale`, and the page shows a badge whenever traffic is not live and fresh.
- **Traffic.** The live source is an unofficial BMTC bus API. Without buses (for example at night), the backend falls back to simulated buses and labels them as such.
- **Hospitals** come from OpenStreetMap. Of about 1,100, only about 1 in 10 says whether it has an emergency department, and none is tagged for trauma or burns. Facilities stay "not checked" until a person verifies them with `python -m goldenpath.hospitals` (see [docs/HOSPITALS.md](docs/HOSPITALS.md)). PM-JAY status is checked by hand, because the official search is behind a CAPTCHA.
- **Not shown:** free beds, ICU availability and doctors on duty. No public live source exists, and stale numbers could send an ambulance to a full hospital.
- **Assumptions,** documented in code and in [docs/CONTRACTS.md](docs/CONTRACTS.md):
  - the delays per traffic signal (10 s) and per level crossing (45 s);
  - the list of flood-prone roads.

## Privacy and security

- **Patient descriptions stay on the phone.** They are kept in memory only, never stored or sent; only the needed facilities (for example "cardiac") go to the server. In Chrome, the speech-to-text step sends audio to Google, and the page says so.
- **No accounts.** The GPS position is used only to plan routes.
- **Services:**
  - rate limits per client IP, security headers and compression;
  - a service key on internal endpoints;
  - CORS restricted to the vehicle page.
- **Built page:** a Content-Security-Policy that allows scripts only from the site, and network requests only to its own APIs and the map tiles.
- **Still open:** the read-only APIs need no key (within the rate limit). Per-vehicle device keys are the next step.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest tests -q       # backend, prediction, routing, hospitals, hardening (offline, synthetic graph)
cd responder; npx vitest run                      # GPS logic and the patient keyword rules
npx tsc -b --noEmit; npx oxlint; npm run build    # types, lint, production build
```

## Project layout

```
backend/        data collection API: BMTC, weather, traffic processing, retention
goldenpath/     prediction and routing service, hospitals, shared web hardening
mock_backend/   stand-in backend for integration tests
responder/      the vehicle page (React + Vite + MapLibre), service worker in public/sw.js
data/           OSM caches (gitignored) and hospitals_verified.json (maintained by people)
deploy/         Caddyfile
docs/           API contracts, backend, hospitals, deployment, demo media
tests/          pytest suites
```

## Documentation

- [docs/CONTRACTS.md](docs/CONTRACTS.md): HTTP API contracts.
- [docs/HOSPITALS.md](docs/HOSPITALS.md): hospital data sources, the verification workflow, and the patient keyword rules.
- [docs/DEPLOY.md](docs/DEPLOY.md): HTTPS deployment, security layers and offline mode.
- [docs/BACKEND.md](docs/BACKEND.md): data collection, database schema and retention.
- [docs/INTERNAL.md](docs/INTERNAL.md): interfaces of the prediction modules.

## Limitations and next steps

- **Live traffic:** the bus feed is unofficial and its live fields are not yet confirmed.
- **Hospital checks:** few hospital facts have been verified by a person. Checking the main hospitals and their emergency gates is the most valuable next step.
- **Destinations:** they are chosen on the map or from the hospital list; there is no address search yet.
- **Phones:** a phone stops sending GPS to a web page when the screen is locked. Reliable background tracking needs a native app.
- **Language review:** the Hindi and Kannada keywords need review by native speakers.
- **Device keys:** per-vehicle keys for the read-only APIs.
