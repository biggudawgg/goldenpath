#!/usr/bin/env bash
# Starts the backend (8000) and the prediction service (8001) inside a GitHub Codespace; .devcontainer runs it on
# every start. The first start downloads Bengaluru's roads, hospitals and level crossings from OSM (a few minutes).
# Make the ports public so the site can reach them:  gh codespace ports visibility 8000:public 8001:public -c <name>
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p logs
# the site allowed to call the services (CORS); one key shared by the two services, new on each start
export CORS_ORIGINS="${GP_SITE_ORIGIN:-https://goldenpath-delta.vercel.app}"
export GP_CORS_ORIGINS="$CORS_ORIGINS"
export GP_SERVICE_KEY="${GP_SERVICE_KEY:-$(python -c 'import secrets; print(secrets.token_urlsafe(32))')}"
pkill -f "uvicorn (backend.app|goldenpath.service)" || true  # a restart must not leave two copies on one port
setsid nohup python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 > logs/backend.log 2>&1 < /dev/null &
GP_BACKEND_URL=http://127.0.0.1:8000 setsid nohup python -m uvicorn goldenpath.service:app --host 127.0.0.1 --port 8001 \
  > logs/predict.log 2>&1 < /dev/null &
echo "GoldenPath services starting; logs in logs/ (prediction is ready when logs/predict.log says 'Application startup complete')"
