import os
import tempfile
from datetime import timedelta
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///" + Path(tempfile.mkdtemp()).as_posix() + "/t.db"
os.environ["SCHEDULER"] = "0"

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from backend import bmtc, config, db, traffic
from backend.db import BusObservation, SegmentSpeed, SourceStatus, utcnow
from goldenpath.graph import synthetic_graph

db.init_db()
G = synthetic_graph()
traffic.set_graph(G)
app = FastAPI()
app.include_router(traffic.router)
client = TestClient(app)
*_, D = next(iter(G.edges(keys=True, data=True)))
SID = D["segment_id"]
(la1, lo1), (la2, lo2) = D["coords"]


KEY = {"X-Service-Key": "test-key"}


@pytest.fixture(autouse=True)
def service_key(monkeypatch):
    monkeypatch.setattr(config, "SERVICE_KEY", "test-key")


def test_watch_needs_the_service_key(monkeypatch):
    monkeypatch.setattr(traffic, "WATCHED", {})
    route = {"route_id": "x", "coords": [[12.97, 77.59], [12.96, 77.60]]}
    assert client.post("/api/traffic/watch", json=route).status_code == 403
    assert client.post("/api/traffic/watch", json=route, headers={"X-Service-Key": "wrong"}).status_code == 403
    assert client.post("/api/traffic/watch", json=route, headers=KEY).status_code == 200
    monkeypatch.setattr(config, "SERVICE_KEY", "")  # no key configured: same-machine callers only
    assert client.post("/api/traffic/watch", json=route).status_code == 403  # the test client is not loopback
    local = TestClient(app, client=("127.0.0.1", 5000))
    assert local.post("/api/traffic/watch", json=route).status_code == 200


@pytest.fixture
def s():
    with db.SessionLocal() as s:
        s.execute(delete(BusObservation))
        s.execute(delete(SegmentSpeed))
        s.commit()
        yield s


def fix(bus, f, t, halted=False, src="live"):
    return BusObservation(bus_id=bus, route_id="X", lat=la1 + (la2 - la1) * f, lon=lo1 + (lo2 - lo1) * f,
                          timestamp=t, halted=halted, source=src)


def test_speed_on_known_segment(s):
    t = utcnow() - timedelta(minutes=5)
    s.add_all([fix("b", 0.2, t), fix("b", 0.4, t + timedelta(seconds=20), src="mock")])
    s.commit()
    assert traffic.process_traffic(s) == 1
    r = s.scalars(select(SegmentSpeed)).one()
    assert r.segment_id == SID and r.n_samples == 1 and r.source == "mock"
    assert r.speed_kph == pytest.approx(0.2 * D["length"] / 20 * 3.6, rel=0.01)


def test_invalid_pairs_dropped(s):
    t = utcnow() - timedelta(minutes=5)
    s.add_all([
        fix("teleport", 0.2, t), fix("teleport", 1.0, t + timedelta(seconds=10)),  # ~144 kph
        fix("halt", 0.2, t, halted=True), fix("halt", 0.4, t + timedelta(seconds=20)),
        fix("dup", 0.2, t), fix("dup", 0.4, t + timedelta(seconds=5)),
    ])
    s.commit()
    assert traffic.process_traffic(s) == 0


def test_processing_prunes_old_rows(s):
    now = utcnow()
    s.add_all([fix("old", 0.2, now - timedelta(days=2)), fix("new", 0.2, now - timedelta(hours=1)),
               SegmentSpeed(segment_id=SID, timestamp=now - timedelta(days=31), speed_kph=20, n_samples=1, source="live"),
               SegmentSpeed(segment_id=SID, timestamp=now - timedelta(days=29), speed_kph=20, n_samples=1, source="live")])
    s.commit()
    traffic.process_traffic(s)
    assert [o.bus_id for o in s.scalars(select(BusObservation))] == ["new"]
    assert len(s.scalars(select(SegmentSpeed)).all()) == 1


def test_upsert_idempotent(s):
    t = utcnow() - timedelta(minutes=5)
    s.add_all([fix("b", 0.2, t), fix("b", 0.4, t + timedelta(seconds=20))])
    s.commit()
    assert traffic.process_traffic(s) == traffic.process_traffic(s) == 1
    assert len(s.scalars(select(SegmentSpeed)).all()) == 1


def test_mock_collect(s, monkeypatch):
    monkeypatch.setattr(config, "BMTC_MODE", "mock")
    n = bmtc.collect_bmtc(s)
    assert n == len(traffic.CORRIDORS) * bmtc.BUSES_PER_CORRIDOR
    assert s.get(SourceStatus, "bmtc").mode == "mock"
    assert {o.source for o in s.scalars(select(BusObservation))} == {"mock"}


def test_live_collect_parses_geoquery_and_falls_back(s, monkeypatch):
    bus = {"session": {"_vehicleId": "KA57F6034", "_routeName": "500-D"},
           "parameters": {"lat": 12.92, "lon": 77.62, "time": 1797092864000, "isHalted": False}}
    junk = {"session": {"_vehicleId": None}, "parameters": {}}
    payload = {"buses": [bus, junk, None]}

    class R:
        def raise_for_status(self): pass
        def json(self): return payload

    monkeypatch.setattr(config, "BMTC_MODE", "live")
    monkeypatch.setattr(config, "BMTC_BASE_URL", "https://geoquery.example")
    monkeypatch.setattr(bmtc.httpx, "post", lambda *a, **kw: R())
    rows = bmtc.fetch_live([(12.92, 77.62), (12.93, 77.63)])  # same bus seen from two points: one row
    assert len(rows) == 1 and rows[0]["route_id"] == "500-D" and rows[0]["timestamp"].year == 2026
    assert bmtc.collect_bmtc(s) == 1 and s.get(SourceStatus, "bmtc").mode == "live"
    payload["buses"] = []  # empty feed: labelled mock fallback, not silence
    assert bmtc.collect_bmtc(s) > 0 and s.get(SourceStatus, "bmtc").mode == "mock"


def test_watched_route_is_polled_then_expires(s, monkeypatch):
    route = [[12.90 + i * 0.001, 77.60] for i in range(91)]  # ~10 km north-south
    assert client.post("/api/traffic/watch", json={"route_id": "r1", "coords": [[0, 0], [0, 1]]}, headers=KEY).status_code == 422
    r = client.post("/api/traffic/watch", json={"route_id": "r1", "coords": route}, headers=KEY)
    assert r.status_code == 200 and 4 <= r.json()["points"] <= 6
    asked = []

    class R:
        def raise_for_status(self): pass
        def json(self): return {"buses": []}

    def post(url, json, timeout):
        nb = json["requiredFields"]["nearbyBuses"]
        asked.append((float(nb["lat"]), float(nb["lng"])))
        return R()

    monkeypatch.setattr(config, "BMTC_MODE", "live")
    monkeypatch.setattr(config, "BMTC_BASE_URL", "https://geoquery.example")
    monkeypatch.setattr(bmtc.httpx, "post", post)
    bmtc.collect_bmtc(s)
    assert (12.90, 77.60) in asked and (12.99, 77.60) in asked  # both ends of the watched route
    traffic.WATCHED["r1"] = (traffic.WATCHED["r1"][0], utcnow() - timedelta(seconds=1))
    assert traffic.watched_points() == [] and "r1" not in traffic.WATCHED


def test_full_watch_list_drops_the_oldest(monkeypatch):
    monkeypatch.setattr(traffic, "WATCHED", {})
    monkeypatch.setattr(traffic, "MAX_WATCHED", 2)
    route = [[12.97, 77.59], [12.96, 77.60]]
    for rid in ("a", "b", "a", "c"):  # re-posting "a" extends it, so "b" expires first
        assert client.post("/api/traffic/watch", json={"route_id": rid, "coords": route}, headers=KEY).status_code == 200
    assert set(traffic.WATCHED) == {"a", "c"}


def test_observations_endpoint(s):
    t = utcnow() - timedelta(minutes=5)
    s.add_all([fix("b", 0.2, t), fix("b", 0.4, t + timedelta(seconds=20))])
    s.commit()
    traffic.process_traffic(s)
    since = (utcnow() - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    body = client.get("/api/traffic/observations", params={"since": since}).json()
    o = body["observations"][0]
    assert set(o) == {"segment_id", "timestamp", "speed_kph", "n_samples"} and o["segment_id"] == SID
    assert isinstance(o["n_samples"], int) and o["timestamp"].endswith("Z") and "generated_at" in body
    assert client.get("/api/traffic/observations").status_code == 422
    assert client.get("/api/traffic/observations", params={"since": "nope"}).status_code == 422
    assert len(client.get("/api/traffic/corridors").json()["corridors"]) == len(traffic.CORRIDORS)
