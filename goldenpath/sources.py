"""Inputs from Person 1's backend (docs/CONTRACTS.md §1). Without GP_BACKEND_URL everything is simulated and labelled so."""
import os
from datetime import datetime, timedelta, timezone

import httpx
import pandas as pd

BACKEND = os.environ.get("GP_BACKEND_URL", "").rstrip("/")
OBS_COLS = ["segment_id", "timestamp", "speed_kph", "n_samples"]


def _get(path, **params):
    r = httpx.get(f"{BACKEND}{path}", params=params, timeout=10)
    r.raise_for_status()
    return r.json()


def fetch_observations(since: datetime) -> pd.DataFrame:
    """Live BMTC-derived segment speeds since `since`. Raises if the backend is unreachable."""
    body = _get("/api/traffic/observations", since=since.isoformat())
    df = pd.DataFrame(body["observations"], columns=OBS_COLS)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df.attrs["source"] = body.get("source", "live")  # "mock" when the backend fed simulated buses
    return df


def fetch_weather() -> dict:
    return _get("/api/weather/current")


def watch_route(route_id: str, coords) -> None:
    """Ask the backend to look for BMTC buses along this route (CONTRACTS §1)."""
    key = os.environ.get("GP_SERVICE_KEY")
    httpx.post(f"{BACKEND}/api/traffic/watch", json={"route_id": route_id, "coords": coords},
               headers={"X-Service-Key": key} if key else {}, timeout=3).raise_for_status()


def live_enabled() -> bool:
    return bool(BACKEND)


def now() -> datetime:
    return datetime.now(timezone.utc)


def history_window(days=14):
    return now() - timedelta(days=days)
