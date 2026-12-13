"""One process serving both: /api -> backend, /v1 -> prediction service, both started."""
import os

os.environ["GP_OFFLINE"] = "1"

from fastapi.testclient import TestClient

from goldenpath import graph


def test_one_server_routes_both_and_starts_both(monkeypatch):
    monkeypatch.setattr(graph, "build_graph", lambda **kw: graph.synthetic_graph())  # fast, no OSM
    from deploy.server import app
    with TestClient(app) as c:
        assert c.get("/api/health").json() == {"status": "ok", "db": "ok"}
        h = c.get("/v1/health").json()
        assert h["status"] == "ok" and h["graph_source"] == "synthetic"  # the prediction service's startup ran
        assert c.get("/v1/nope").status_code == 404 and c.get("/api/nope").status_code == 404
