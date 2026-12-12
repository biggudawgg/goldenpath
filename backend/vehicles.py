"""Vehicle list, responder location uploads, sharing toggle, history."""
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from backend import config
from backend.auth import require_role
from backend.db import LocationUpdate, Vehicle, get_db, utcnow

router = APIRouter()
_iso = lambda d: d.isoformat() if d else None


def _utc(d):
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


class LocationBody(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracy_m: float | None = Field(None, ge=0)
    heading: float | None = Field(None, ge=0, lt=360)
    speed_kph: float | None = Field(None, ge=0, le=300)
    timestamp: datetime | None = None
    status: Literal["available", "en_route", "busy"] | None = None

    @field_validator("timestamp")
    @classmethod
    def _ts(cls, v):
        if v is None:
            return None
        v = _utc(v)
        if v > utcnow() + timedelta(minutes=5):
            raise ValueError("timestamp is more than 5 minutes in the future")
        return v


class SharingBody(BaseModel):
    sharing: bool


def _own_vehicle(vehicle_id, user, db):
    v = db.get(Vehicle, vehicle_id)
    if not v:
        raise HTTPException(404, "Unknown vehicle")
    if user.vehicle_id != vehicle_id:
        raise HTTPException(403, "Not your vehicle")
    return v


@router.get("/api/vehicles")
def list_vehicles(_=Depends(require_role("dispatcher", "admin")), db=Depends(get_db)):
    now, out = utcnow(), []
    for v in db.scalars(select(Vehicle).order_by(Vehicle.vehicle_id)):
        age = (now - v.updated_at).total_seconds() if v.updated_at else None
        out.append({
            "vehicle_id": v.vehicle_id, "type": v.type, "registration": v.registration,
            "status": v.status if v.sharing else "offline", "sharing": v.sharing,
            "lat": v.lat, "lon": v.lon, "heading": v.heading, "speed_kph": v.speed_kph,
            "accuracy_m": v.accuracy_m, "updated_at": _iso(v.updated_at),
            "stale": v.sharing and (age is None or age > config.STALE_LOCATION_S),
            "location_age_s": age,
        })
    return {"vehicles": out}


@router.post("/api/vehicles/{vehicle_id}/location")
def post_location(vehicle_id: str, b: LocationBody, user=Depends(require_role("responder")), db=Depends(get_db)):
    v = _own_vehicle(vehicle_id, user, db)
    b.timestamp = b.timestamp or utcnow()
    db.add(LocationUpdate(vehicle_id=vehicle_id, user_id=user.id, lat=b.lat, lon=b.lon,
                          accuracy_m=b.accuracy_m, heading=b.heading, speed_kph=b.speed_kph, timestamp=b.timestamp))
    if v.updated_at is None or b.timestamp > v.updated_at:  # late uploads must not move the vehicle back
        v.lat, v.lon, v.heading, v.speed_kph, v.accuracy_m, v.updated_at = b.lat, b.lon, b.heading, b.speed_kph, b.accuracy_m, b.timestamp
    if b.status:
        v.status = b.status
    elif v.status == "offline":
        v.status = "en_route"
    v.sharing = True
    db.commit()
    return {"ok": True}


@router.post("/api/vehicles/{vehicle_id}/sharing")
def set_sharing(vehicle_id: str, b: SharingBody, user=Depends(require_role("responder")), db=Depends(get_db)):
    v = _own_vehicle(vehicle_id, user, db)
    v.sharing = b.sharing
    if not b.sharing:
        v.status = "offline"
    db.commit()
    return {"ok": True}


@router.get("/api/vehicles/{vehicle_id}/history")
def history(vehicle_id: str, since: datetime | None = None, limit: int = Query(500, ge=1, le=5000),
            _=Depends(require_role("dispatcher", "admin")), db=Depends(get_db)):
    if not db.get(Vehicle, vehicle_id):
        raise HTTPException(404, "Unknown vehicle")
    since = _utc(since) if since else utcnow() - timedelta(hours=24)
    rows = db.scalars(select(LocationUpdate).where(LocationUpdate.vehicle_id == vehicle_id, LocationUpdate.timestamp >= since)
                      .order_by(LocationUpdate.timestamp.desc()).limit(limit)).all()[::-1]  # newest `limit`, oldest first
    return {"vehicle_id": vehicle_id, "points": [
        {"lat": r.lat, "lon": r.lon, "timestamp": _iso(r.timestamp), "speed_kph": r.speed_kph,
         "heading": r.heading, "accuracy_m": r.accuracy_m} for r in rows]}
