# Deploying GoldenPath with HTTPS

Phones only share GPS and the microphone with HTTPS sites. `deploy/Caddyfile` puts the vehicle page, the backend (`/api`) and the prediction service (`/v1`) behind one HTTPS address. Caddy gets the certificate itself. One address also means the browser makes no cross-site requests, so CORS isn't involved.

Not yet tested: Caddy was not available when this was written. Run `caddy validate --config deploy/Caddyfile` first.

## 1. Build the page for one origin

```powershell
cd responder
$env:VITE_BACKEND_URL=""; $env:VITE_PREDICTION_URL=""
npm run build          # responder/dist, with a Content-Security-Policy that allows only this site and the map tiles
```

## 2. Run the services on the machine (not exposed directly)

```powershell
$env:GP_SERVICE_KEY = "<long random value>"   # python -c "import secrets; print(secrets.token_urlsafe(32))"
.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
$env:GP_BACKEND_URL="http://127.0.0.1:8000"
.venv\Scripts\python.exe -m uvicorn goldenpath.service:app --host 127.0.0.1 --port 8001
```

Set the same `GP_SERVICE_KEY` in both terminals. uvicorn trusts `X-Forwarded-For` from 127.0.0.1 by default, so the rate limit sees the real phone IPs behind Caddy. If Caddy runs on another machine, add `--forwarded-allow-ips <Caddy's IP>`.

## 3. Caddy

Install: `winget install CaddyServer.Caddy`. Then, from the repo root:

- **With a domain** pointing at this machine, ports 80 and 443 open: `$env:GP_DOMAIN="goldenpath.example.org"; caddy run --config deploy/Caddyfile`. The Let's Encrypt certificate is automatic.
- **Without a domain** (demo on phones): serve plain HTTP locally and let a tunnel add HTTPS:
  ```powershell
  $env:GP_DOMAIN=":8080"; caddy run --config deploy/Caddyfile
  cloudflared tunnel --url http://localhost:8080    # prints an https://....trycloudflare.com address
  ```
- **Laptop only:** leave `GP_DOMAIN` unset. Caddy serves https://localhost with its own local certificate (`caddy trust` once).

## What protects what

| Layer | Protection |
|---|---|
| Caddy | HTTPS + HSTS, security headers, GPS and microphone only for this site, compression, `/api/traffic/watch` refused from outside |
| Page (`index.html`) | Content-Security-Policy: scripts only from this site, network only to its own APIs and tiles.openfreemap.org |
| Both services (`goldenpath/web.py`) | Rate limit per client IP (429), security headers, gzip |
| Backend | `POST /api/traffic/watch` needs `GP_SERVICE_KEY` |
| Prediction service | CORS only for `GP_CORS_ORIGINS` |

Still open: no auth on the read-only APIs (routes, hospitals, weather, traffic), so anyone can query them, within the rate limit. Per-vehicle device keys would close that.

## Offline (no signal)

The production build registers `responder/public/sw.js`, a service worker:

| What | Offline behaviour |
|---|---|
| The app and its files | opens with no signal |
| Map tiles already viewed | shown (up to 3,000 kept) |
| Last hospital list and weather | shown, marked "saved / no signal" |
| Routes and live traffic | not cached: stale traffic shown as current would mislead. A trip shows the straight-line distance and direction instead |

Crews can also "Add to home screen" (`manifest.webmanifest`). Bump `VERSION` in `sw.js` when its caching rules change, so old caches are dropped.

## Google Cloud Run (via GitHub Actions)

The backend and the prediction service run together in one container (`Dockerfile`, `deploy/server.py`) on Cloud Run in Mumbai (`asia-south1`). The backend is served under `/api` and the prediction service under `/v1`, at one HTTPS address. The vehicle page stays on Vercel.

1. **Billing must be enabled** on the Google Cloud project; Cloud Run needs it.
2. **One-time setup:** run `bash deploy/gcp-setup.sh`, with `gcloud` and `gh` logged in. It enables the APIs, creates an image registry and a deployer service account, sets up keyless GitHub → Google Cloud login (Workload Identity Federation, limited to this repository), and sets the repository variables the workflow reads.
3. **Deploy:** every push that touches the services runs `.github/workflows/deploy-gcp.yml`. To run it by hand: `gh workflow run deploy-gcp.yml --ref vehicle-only`. The run summary shows the service address.
4. **Point the page at it:** set `VITE_BACKEND_URL` and `VITE_PREDICTION_URL` on Vercel to that address, then redeploy the page.

Settings:

- **One instance, always on, with CPU always allocated.** The data collectors run in the background, the route-watch list is kept in memory, and the database is a single SQLite file. That costs roughly US$50 a month.
- **To make it nearly free:** set the repository variable `MIN_INSTANCES=0`. The trade-offs:
  - the first request after an idle spell waits about a minute while the model trains;
  - traffic is collected only while requests arrive.
- **The database resets** whenever the instance restarts. Traffic history rebuilds from the live feed, and weather is fetched again.
