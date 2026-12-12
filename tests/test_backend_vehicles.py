import os
import tempfile

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "v.db").replace("\\", "/")
os.environ["SCHEDULER"] = "0"

from datetime import timedelta  # noqa: E402

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend import auth, config, db, vehicles  # noqa: E402

app = FastAPI()
app.include_router(auth.router)
app.include_router(vehicles.router)
client = TestClient(app)
PW = "correct-horse"


@pytest.fixture(autouse=True)
def fresh():
    db.Base.metadata.drop_all(db.engine)
    db.init_db()
    with db.SessionLocal() as s:
        s.add_all([db.Vehicle(vehicle_id="AMB-01", type="ambulance", status="offline"),
                   db.Vehicle(vehicle_id="AMB-02", type="ambulance", status="offline")])
        s.flush()
        h = auth.hash_password(PW)
        s.add_all([db.User(username="r1", password_hash=h, role="responder", vehicle_id="AMB-01"),
                   db.User(username="d", password_hash=h, role="dispatcher"),
                   db.User(username="off", password_hash=h, role="dispatcher", active=False)])
        s.commit()


def login(u, pw=PW):
    return client.post("/api/auth/login", json={"username": u, "password": pw})


def hdr(u):
    return {"Authorization": "Bearer " + login(u).json()["token"]}


def loc(h, vid="AMB-01", **kw):
    return client.post(f"/api/vehicles/{vid}/location", json={"lat": 12.97, "lon": 77.59, **kw}, headers=h)


def veh(h):
    return {v["vehicle_id"]: v for v in client.get("/api/vehicles", headers=h).json()["vehicles"]}


def test_login():
    r = login("r1")
    assert r.status_code == 200 and r.json()["role"] == "responder" and r.json()["vehicle_id"] == "AMB-01"
    bad, unk, off = login("r1", "nope"), login("ghost"), login("off")
    assert bad.status_code == unk.status_code == off.status_code == 401
    assert bad.json() == unk.json() == off.json()


def test_token_checks():
    assert client.get("/api/vehicles").status_code == 401
    assert client.get("/api/vehicles", headers={"Authorization": "Bearer junk"}).status_code == 401
    h = hdr("d")
    with db.SessionLocal() as s:
        for x in s.query(db.AuthSession):
            x.expires_at = db.utcnow() - timedelta(seconds=1)
        s.commit()
    assert client.get("/api/vehicles", headers=h).status_code == 401
    with db.SessionLocal() as s:
        assert s.query(db.AuthSession).count() == 0  # expired row deleted


def test_logout():
    h = hdr("d")
    assert client.post("/api/auth/logout", headers=h).json() == {"ok": True}
    assert client.get("/api/vehicles", headers=h).status_code == 401


def test_roles():
    r, d = hdr("r1"), hdr("d")
    assert client.get("/api/vehicles", headers=r).status_code == 403
    assert loc(r, "AMB-02").status_code == 403
    assert loc(d).status_code == 403
    assert loc(r, "NOPE").status_code == 404


def test_location_flow():
    r, d = hdr("r1"), hdr("d")
    assert loc(r, speed_kph=30, heading=90).json() == {"ok": True}
    v = veh(d)["AMB-01"]
    assert v["sharing"] and not v["stale"] and v["status"] == "en_route" and v["lat"] == 12.97
    assert veh(d)["AMB-02"]["status"] == "offline"


def test_validation():
    r = hdr("r1")
    assert loc(r, lat=91).status_code == 422
    assert loc(r, heading=360).status_code == 422
    assert loc(r, status="bogus").status_code == 422
    assert loc(r, timestamp=(db.utcnow() + timedelta(minutes=10)).isoformat()).status_code == 422
    assert loc(r, timestamp=(db.utcnow() + timedelta(minutes=1)).isoformat()).status_code == 200


def test_out_of_order_and_history():
    r, d = hdr("r1"), hdr("d")
    now = db.utcnow()
    t = lambda m: (now - timedelta(minutes=m)).isoformat()
    loc(r, lat=10, timestamp=t(1))
    loc(r, lat=11, timestamp=t(5))  # older: stored, vehicle unchanged
    loc(r, lat=12, timestamp=t(3).replace("+00:00", ""))  # naive -> UTC
    assert veh(d)["AMB-01"]["lat"] == 10
    pts = client.get("/api/vehicles/AMB-01/history", headers=d).json()["points"]
    assert [p["lat"] for p in pts] == [11, 12, 10]
    assert len(client.get("/api/vehicles/AMB-01/history?limit=2", headers=d).json()["points"]) == 2
    assert client.get("/api/vehicles/AMB-01/history?limit=0", headers=d).status_code == 422
    assert client.get("/api/vehicles/AMB-01/history", headers=r).status_code == 403


def test_stale(monkeypatch):
    r, d = hdr("r1"), hdr("d")
    loc(r, timestamp=(db.utcnow() - timedelta(seconds=30)).isoformat())
    assert not veh(d)["AMB-01"]["stale"]
    monkeypatch.setattr(config, "STALE_LOCATION_S", 10)
    v = veh(d)["AMB-01"]
    assert v["stale"] and v["location_age_s"] > 10


def test_sharing_off():
    r, d = hdr("r1"), hdr("d")
    loc(r, status="busy")
    assert veh(d)["AMB-01"]["status"] == "busy"
    assert client.post("/api/vehicles/AMB-01/sharing", json={"sharing": False}, headers=r).json() == {"ok": True}
    v = veh(d)["AMB-01"]
    assert v["status"] == "offline" and not v["sharing"] and not v["stale"]
    assert client.post("/api/vehicles/AMB-02/sharing", json={"sharing": False}, headers=r).status_code == 403


def test_assignment_flow():
    r, d = hdr("r1"), hdr("d")
    job = {"destination": [12.9293, 77.6182], "label": "St John's Hospital"}
    assert client.post("/api/vehicles/AMB-01/assignment", json=job, headers=r).status_code == 403  # crew can't assign
    assert client.post("/api/vehicles/NOPE/assignment", json=job, headers=d).status_code == 404
    assert client.post("/api/vehicles/AMB-01/assignment", json={**job, "destination": [200, 0]}, headers=d).status_code == 422
    assert client.get("/api/vehicles/AMB-01/assignment", headers=r).json() == {"assignment": None}
    assert client.post("/api/vehicles/AMB-01/assignment", json={**job, "label": "old"}, headers=d).status_code == 200
    assert client.post("/api/vehicles/AMB-01/assignment", json=job, headers=d).status_code == 200
    a = client.get("/api/vehicles/AMB-01/assignment", headers=r).json()["assignment"]
    assert a["label"] == "St John's Hospital" and a["destination"] == [12.9293, 77.6182]  # newest replaces old
    assert client.get("/api/vehicles/AMB-02/assignment", headers=r).status_code == 403
    assert client.get("/api/vehicles/AMB-01/assignment", headers=d).json()["assignment"]["label"] == a["label"]
    assert client.post("/api/vehicles/AMB-01/assignment/clear", headers=r).status_code == 200
    assert client.get("/api/vehicles/AMB-01/assignment", headers=r).json() == {"assignment": None}


def test_messages():
    r, d = hdr("r1"), hdr("d")
    assert client.post("/api/vehicles/AMB-01/messages", json={"body": "   "}, headers=d).status_code == 422
    assert client.post("/api/vehicles/AMB-01/messages", json={"body": "Go to St John's"}, headers=d).status_code == 200
    first = client.post("/api/vehicles/AMB-01/messages", json={"body": "On my way"}, headers=r).json()["id"]
    assert client.post("/api/vehicles/AMB-02/messages", json={"body": "hi"}, headers=r).status_code == 403
    msgs = client.get("/api/vehicles/AMB-01/messages", headers=r).json()["messages"]
    assert [(m["from"], m["body"]) for m in msgs] == [("d", "Go to St John's"), ("r1", "On my way")]
    assert client.get("/api/vehicles/AMB-01/messages", params={"since_id": first}, headers=d).json()["messages"] == []
    assert client.get("/api/vehicles/AMB-01/messages").status_code == 401
