"""Whole backend app: routers mounted, collectors feed status, §1 contract the prediction service reads."""
from datetime import timedelta

from fastapi.testclient import TestClient

from backend import app as backend_app, bmtc, db, traffic, weather
from goldenpath.graph import synthetic_graph


def test_app_end_to_end(monkeypatch):
    traffic.set_graph(synthetic_graph())
    monkeypatch.setattr(weather, "_fetch", lambda: (_ for _ in ()).throw(RuntimeError("offline")))
    with TestClient(backend_app.app) as c:
        assert c.get("/api/health").json() == {"status": "ok", "db": "ok"}
        # speeds need two fixes per bus: poll BMTC twice, 30 s apart, before processing
        backend_app._run(bmtc.collect_bmtc)
        monkeypatch.setattr(bmtc, "utcnow", lambda: db.utcnow() + timedelta(seconds=30))
        for name, (fn, _) in backend_app.JOBS.items():
            backend_app._run(fn)
        st = c.get("/api/status").json()["sources"]
        assert all(st[n]["fresh"] and st[n]["mode"] in ("live", "mock") for n in backend_app.JOBS)
        w = c.get("/api/weather/current").json()
        assert w["source"] == "mock" and "rain_mm_h" in w
        since = (db.utcnow() - timedelta(hours=1)).isoformat()
        obs = c.get("/api/traffic/observations", params={"since": since}).json()
        assert set(obs) == {"generated_at", "source", "observations"} and obs["source"] == "mock"
        assert obs["observations"], "mock buses on the synthetic graph should yield segment speeds"
        assert c.get("/api/vehicles").status_code == 404  # no dispatcher API: vehicle positions are never served
