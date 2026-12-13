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
