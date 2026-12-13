# Backend and prediction service in one container (deploy/server.py), for Google Cloud Run.
FROM python:3.14-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY backend/ backend/
COPY goldenpath/ goldenpath/
COPY deploy/__init__.py deploy/server.py deploy/
COPY data/hospitals_verified.json data/
# Bengaluru's roads, hospitals and level crossings from OpenStreetMap, baked in: a new instance starts without downloading
RUN python -c "from goldenpath import graph, hospitals; G = graph.build_graph(); graph.level_crossings(G); \
ys = [d['y'] for _, d in G.nodes(data=True)]; xs = [d['x'] for _, d in G.nodes(data=True)]; \
assert G.graph['source'] == 'osm', 'OSM download failed'; print(len(hospitals.load_osm((min(xs), min(ys), max(xs), max(ys)))), 'hospitals')"
RUN useradd --uid 10001 app && chown -R app /app
USER app
# Cloud Run sets PORT and terminates HTTPS in front; only Google's front end reaches the container, so trust its forwarded IP
CMD ["sh", "-c", "export GP_BACKEND_URL=http://127.0.0.1:${PORT:-8080} GP_SERVICE_KEY=${GP_SERVICE_KEY:-$(python -c 'import secrets; print(secrets.token_urlsafe(32))')}; exec uvicorn deploy.server:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips '*'"]
