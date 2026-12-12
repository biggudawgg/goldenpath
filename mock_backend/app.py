"""MOCK of Person 1's backend for integration testing. All data is simulated. Replace with the real backend."""
import os
import random
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="GoldenPath mock backend")

_segments: list[dict] | None = None  # cached (segment_id, free_flow_kph) pairs, fetched once
_vehicles: dict[str, dict] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_segments() -> list[dict]:
    global _segments
    if _segments is None:
        url = os.environ.get("GP_PREDICTION_URL", "http://localhost:8001")
        try:
            feats = httpx.get(f"{url}/v1/segments", timeout=3).json()["features"]
            _segments = [
                {"segment_id": f["properties"]["segment_id"], "free_flow_kph": f["properties"]["free_flow_kph"]}
                for f in feats
            ]
        except Exception:
            return []  # unreachable: empty result, retry on next call
    return _segments


@app.get("/api/traffic/observations")
def observations(since: str | None = None):
    now = _now()
    obs = [
        {"segment_id": s["segment_id"], "timestamp": now,
         "speed_kph": round(s["free_flow_kph"] * random.uniform(0.25, 1.0), 1),
         "n_samples": random.randint(1, 5)}
        for s in _load_segments() if random.random() < 0.3
    ]
    return {"generated_at": now, "source": "mock", "observations": obs}


@app.post("/api/traffic/watch")
def watch(body: dict):
    return {"ok": True}  # mock buses ignore watched routes


@app.get("/api/weather/current")
def weather():
    return {"timestamp": _now(), "rain_mm_h": float(os.environ.get("MOCK_RAIN_MM_H", "0.0")),
            "temperature_c": 24.0, "source": "simulated"}


@app.get("/api/vehicles")
def vehicles():
    return {"vehicles": list(_vehicles.values())}


class Location(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracy_m: float | None = None
    heading: float = 0
    speed_kph: float = 0
    timestamp: str | None = None


@app.post("/api/vehicles/{vehicle_id}/location")
def post_location(vehicle_id: str, body: Location, type: str = "ambulance",
                  authorization: str | None = Header(None)):
    if authorization != f"Bearer {os.environ.get('MOCK_RESPONDER_TOKEN', 'demo-token')}":
        raise HTTPException(status_code=401, detail="invalid token")
    _vehicles[vehicle_id] = {
        "vehicle_id": vehicle_id, "type": type, "lat": body.lat, "lon": body.lon,
        "heading": body.heading, "speed_kph": body.speed_kph,
        "updated_at": body.timestamp or _now(), "status": "en_route",
    }
    return {"ok": True}
