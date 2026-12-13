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


def test_observations_empty_when_prediction_unreachable(monkeypatch):
    monkeypatch.setattr(mock, "_segments", None)
    r = client.get("/api/traffic/observations", params={"since": "2026-12-12T00:00:00Z"})
    assert r.status_code == 200
    assert r.json()["observations"] == []
    assert "generated_at" in r.json()
