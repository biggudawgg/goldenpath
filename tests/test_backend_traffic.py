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
