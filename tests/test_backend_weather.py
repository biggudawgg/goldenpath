import os
import tempfile
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///" + Path(tempfile.mkdtemp()).as_posix() + "/w.db"
os.environ["SCHEDULER"] = "0"

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from backend import config, db, weather
from backend.db import SourceStatus, WeatherRecord

db.init_db()

SAMPLE = {
    "current": {"time": "2026-12-13T10:15", "interval": 900, "precipitation": 0.4, "rain": 0.4, "temperature_2m": 24.6},
    "hourly": {"time": ["2026-12-13T10:00", "2026-12-13T11:00"], "precipitation": [0.4, 1.2],
               "precipitation_probability": [40, 80], "temperature_2m": [24.6, 25.1]},
}

app = FastAPI()
app.include_router(weather.router)
client = TestClient(app)


def _offline(monkeypatch):
    monkeypatch.setattr(config, "WEATHER_MODE", "live")
    monkeypatch.setattr(weather, "_fetch", lambda: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.delenv("MOCK_RAIN_MM_H", raising=False)


def _clear():
    with db.SessionLocal() as s:
        s.execute(delete(WeatherRecord))
        s.execute(delete(SourceStatus))
        s.commit()


def test_parse_sample():
    current, hours = weather.parse(SAMPLE)
    assert current["rain_mm_h"] == pytest.approx(1.6) and current["temperature_c"] == 24.6  # 0.4 mm in 15 min
    assert current["timestamp"].isoformat() == "2026-12-13T10:15:00+00:00"
    assert len(hours) == 2
    assert hours[1]["precip_probability"] == 80.0 and hours[1]["rain_mm_h"] == 1.2
    assert hours[0]["timestamp"].tzinfo is not None


def test_parse_tolerates_nulls():
    p = {"current": {**SAMPLE["current"], "temperature_2m": None},
         "hourly": {**SAMPLE["hourly"], "precipitation": [None, 1.2], "precipitation_probability": [40, None]}}
    current, hours = weather.parse(p)
    assert current["temperature_c"] is None
    assert len(hours) == 1 and hours[0]["rain_mm_h"] == 1.2 and hours[0]["precip_probability"] is None


def test_collect_falls_back_to_mock(monkeypatch):
    _clear()
    _offline(monkeypatch)
    with db.SessionLocal() as s:
        assert weather.collect_weather(s) == 13
    with db.SessionLocal() as s:
        st = s.get(SourceStatus, "weather")
        assert st.mode == "mock" and st.records_last_run == 13
        rows = s.scalars(select(WeatherRecord)).all()
        assert len(rows) == 13 and {r.source for r in rows} == {"mock"}


def test_collect_twice_no_duplicates(monkeypatch):
    _clear()
    _offline(monkeypatch)
    with db.SessionLocal() as s:
        weather.collect_weather(s)
        weather.collect_weather(s)
    with db.SessionLocal() as s:
        assert len(s.scalars(select(WeatherRecord)).all()) == 13


def test_current_endpoint_shape_and_503(monkeypatch):
    _clear()
    _offline(monkeypatch)
    r = client.get("/api/weather/current")
    assert r.status_code == 503 and r.json() == {"detail": "No weather data yet"}
    with db.SessionLocal() as s:
        weather.collect_weather(s)
    r = client.get("/api/weather/current")
    body = r.json()
    assert r.status_code == 200
    assert set(body) == {"timestamp", "rain_mm_h", "temperature_c", "source"}
    assert body["source"] == "mock" and body["rain_mm_h"] == 0.0 and body["temperature_c"] == 24.0


def test_forecast_endpoint(monkeypatch):
    _clear()
    _offline(monkeypatch)
    with db.SessionLocal() as s:
        weather.collect_weather(s)
    body = client.get("/api/weather/forecast?hours=6").json()
    assert set(body) == {"source", "fetched_at", "hours"}
    assert body["source"] == "mock"
    stamps = [h["timestamp"] for h in body["hours"]]
    assert len(stamps) == 6 and stamps == sorted(stamps)
    assert set(body["hours"][0]) == {"timestamp", "rain_mm_h", "precip_probability", "temperature_c"}
    assert client.get("/api/weather/forecast?hours=0").status_code == 422
    assert client.get("/api/weather/forecast?hours=13").status_code == 422
