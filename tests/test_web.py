"""Shared hardening: rate limit, security headers, gzip."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from goldenpath.web import RateLimit, harden


def test_rate_limit_refills_and_isolates_clients():
    now = [0.0]
    rl = RateLimit(None, per_min=60, burst=3, clock=lambda: now[0])  # 1 token/s
    assert [rl.allow("a") for _ in range(3)] == [0, 0, 0]
    assert rl.allow("a") == 1.0  # empty: next token in 1 s
    assert rl.allow("b") == 0  # another client is unaffected
    now[0] = 2.0
    assert rl.allow("a") == 0 and rl.allow("a") == 0 and rl.allow("a") > 0


def test_harden_app(monkeypatch):
    monkeypatch.setenv("GP_RATE_PER_MIN", "60")
    monkeypatch.setenv("GP_RATE_BURST", "2")
    app = FastAPI()
    harden(app)

    @app.get("/big")
    def big():
        return {"x": "y" * 5000}

    c = TestClient(app)
    r = c.get("/big", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip" and r.json()["x"] == "y" * 5000
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    c.get("/big")
    r = c.get("/big")
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1 and r.json() == {"detail": "Too many requests"}
    assert r.headers["x-content-type-options"] == "nosniff"
    assert c.options("/big").status_code != 429  # CORS preflights never count


def test_prediction_service_sends_the_service_key(monkeypatch):
    from goldenpath import sources
    sent = {}

    class R:
        def raise_for_status(self): pass

    monkeypatch.setattr(sources, "BACKEND", "http://b")
    monkeypatch.setattr(sources.httpx, "post", lambda url, json, headers, timeout: sent.update(url=url, headers=headers) or R())
    monkeypatch.setenv("GP_SERVICE_KEY", "s3cret")
    sources.watch_route("r1", [[12.97, 77.59], [12.96, 77.6]])
    assert sent == {"url": "http://b/api/traffic/watch", "headers": {"X-Service-Key": "s3cret"}}


def test_prediction_cors_only_for_the_vehicle_page():
    from goldenpath import service
    c = TestClient(service.app)  # no lifespan: preflights never reach the routes
    pre = {"Access-Control-Request-Method": "POST"}
    ok = c.options("/v1/route", headers={"Origin": "http://localhost:5173", **pre})
    bad = c.options("/v1/route", headers={"Origin": "https://evil.example", **pre})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "access-control-allow-origin" not in bad.headers
