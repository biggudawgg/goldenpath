"""Weather feed: Open-Meteo collector (no API key) with labelled mock fallback, plus the public API routes."""
import logging
import os
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend import config, db
from backend.db import WeatherRecord, get_db, utcnow

log = logging.getLogger(__name__)
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
router = APIRouter()


def _utc(s: str) -> datetime:
    """Open-Meteo with timezone=UTC returns naive local-UTC strings like '2026-12-13T10:00'."""
    t = datetime.fromisoformat(s)
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


def _fetch() -> dict:
    r = httpx.get(OPEN_METEO_URL, timeout=10, params={
        "latitude": config.CITY_LAT, "longitude": config.CITY_LON,
        "current": "precipitation,rain,temperature_2m",
        "hourly": "precipitation,precipitation_probability,temperature_2m",
        "forecast_hours": 12, "timezone": "UTC"})
    r.raise_for_status()
    return r.json()


def parse(payload: dict) -> tuple[dict, list[dict]]:
    cur, h = payload["current"], payload["hourly"]
    num = lambda v: None if v is None else float(v)  # Open-Meteo sends null for values it lacks
    # current "precipitation" is mm over the preceding interval (15 min): scale to mm/h, or flood avoidance (5 mm/h) fires 4x too late
    current = {"timestamp": _utc(cur["time"]), "rain_mm_h": float(cur["precipitation"]) * 3600 / (cur.get("interval") or 900),
               "temperature_c": num(cur.get("temperature_2m"))}
    # hourly "precipitation" is mm over the preceding hour, already mm/h; an hour without it is skipped, not guessed as dry
    hours = [{"timestamp": _utc(t), "rain_mm_h": float(p), "precip_probability": num(pp), "temperature_c": num(tc)}
             for t, p, pp, tc in zip(h["time"], h["precipitation"], h["precipitation_probability"], h["temperature_2m"])
             if p is not None]
    return current, hours


def mock(now: datetime | None = None) -> tuple[dict, list[dict]]:
    """MOCK: simulated weather, not real data. Rain from env MOCK_RAIN_MM_H (default 0), temperature fixed 24 C."""
    now = (now or utcnow()).replace(minute=0, second=0, microsecond=0)
    rain = float(os.environ.get("MOCK_RAIN_MM_H", "0"))
    prob = 100.0 if rain > 0 else 0.0
    current = {"timestamp": now, "rain_mm_h": rain, "temperature_c": 24.0}
    hours = [{"timestamp": now + timedelta(hours=i), "rain_mm_h": rain, "precip_probability": prob, "temperature_c": 24.0}
             for i in range(12)]
    return current, hours


def _upsert(s: Session, kind: str, rec: dict, source: str, fetched: datetime) -> None:
    row = s.scalar(select(WeatherRecord).where(WeatherRecord.timestamp == rec["timestamp"], WeatherRecord.kind == kind))
    row = row or WeatherRecord(timestamp=rec["timestamp"], kind=kind)
    row.rain_mm_h, row.temperature_c = rec["rain_mm_h"], rec["temperature_c"]
    row.precip_probability = rec.get("precip_probability")
    row.fetched_at, row.source = fetched, source
    s.add(row)


def collect_weather(s: Session) -> int:
    fetched = utcnow()
    if config.WEATHER_MODE == "mock":
        mode, source, (current, hours) = "mock", "mock", mock(fetched)
    else:
        try:
            current, hours = parse(_fetch())
            mode, source = "live", "open-meteo"
        except Exception as e:  # upstream failure must not break the scheduler
            log.warning("Open-Meteo fetch failed, using mock weather: %s", e)
            mode, source, (current, hours) = "mock", "mock", mock(fetched)
    _upsert(s, "current", current, source, fetched)
    for rec in hours:
        _upsert(s, "forecast", rec, source, fetched)
    n = 1 + len(hours)
    db.mark_source(s, "weather", True, n, mode=mode)
    s.commit()
    return n


@router.get("/api/weather/current")
def weather_current(s: Session = Depends(get_db)):
    row = s.scalar(select(WeatherRecord).where(WeatherRecord.kind == "current").order_by(WeatherRecord.timestamp.desc()))
    if row is None:
        raise HTTPException(503, "No weather data yet")
    return {"timestamp": row.timestamp.isoformat(), "rain_mm_h": row.rain_mm_h,
            "temperature_c": row.temperature_c, "source": row.source}


@router.get("/api/weather/forecast")
def weather_forecast(hours: int = Query(6, ge=1, le=12), s: Session = Depends(get_db)):
    latest = s.scalar(select(WeatherRecord).where(WeatherRecord.kind == "forecast")
                      .order_by(WeatherRecord.fetched_at.desc(), WeatherRecord.timestamp).limit(1))
    if latest is None:
        raise HTTPException(503, "No weather data yet")
    floor = utcnow().replace(minute=0, second=0, microsecond=0)
    rows = s.scalars(select(WeatherRecord).where(
        WeatherRecord.kind == "forecast", WeatherRecord.fetched_at == latest.fetched_at,
        WeatherRecord.timestamp >= floor).order_by(WeatherRecord.timestamp).limit(hours)).all()
    return {"source": latest.source, "fetched_at": latest.fetched_at.isoformat(),
            "hours": [{"timestamp": r.timestamp.isoformat(), "rain_mm_h": r.rain_mm_h,
                       "precip_probability": r.precip_probability, "temperature_c": r.temperature_c} for r in rows]}
