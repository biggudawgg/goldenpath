import os

os.environ["GP_PREDICTION_URL"] = "http://127.0.0.1:9"  # nothing listens here

from fastapi.testclient import TestClient

from mock_backend import app as mock
from mock_backend.app import app

client = TestClient(app)


def test_weather_shape():
    r = client.get("/api/weather/current")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"timestamp", "rain_mm_h", "temperature_c", "source"}
    assert body["source"] == "simulated"


def test_post_location_requires_token():
    r = client.post("/api/vehicles/AMB-07/location", json={"lat": 12.97, "lon": 77.59})
    assert r.status_code == 401
    r = client.post("/api/vehicles/AMB-07/location", json={"lat": 12.97, "lon": 77.59},
                    headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_post_location_then_listed():
    r = client.post("/api/vehicles/AMB-07/location?type=ambulance",
                    json={"lat": 12.97, "lon": 77.59, "timestamp": "2026-12-12T10:00:00+00:00"},
                    headers={"Authorization": "Bearer demo-token"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    vehicles = client.get("/api/vehicles").json()["vehicles"]
    amb = next(v for v in vehicles if v["vehicle_id"] == "AMB-07")
    assert amb["lat"] == 12.97 and amb["status"] == "en_route" and amb["type"] == "ambulance"
    assert amb["updated_at"] == "2026-12-12T10:00:00+00:00"


def test_invalid_lat_rejected():
    r = client.post("/api/vehicles/AMB-07/location", json={"lat": 91, "lon": 0},
                    headers={"Authorization": "Bearer demo-token"})
    assert r.status_code == 422


def test_observations_empty_when_prediction_unreachable(monkeypatch):
    monkeypatch.setattr(mock, "_segments", None)
    r = client.get("/api/traffic/observations", params={"since": "2026-12-12T00:00:00Z"})
    assert r.status_code == 200
    assert r.json()["observations"] == []
    assert "generated_at" in r.json()
