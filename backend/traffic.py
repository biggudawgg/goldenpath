"""Turn raw bus fixes into per-segment speeds, and serve them (CONTRACTS §1 and §5)."""
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median

import numpy as np
import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend import config, db
from backend.db import BusObservation, SegmentSpeed, get_db, utcnow
from goldenpath import graph as gp

log = logging.getLogger(__name__)
router = APIRouter()

# Polylines are rough waypoints, not surveyed geometry. Buses are assigned to a corridor by position, never by route number.
CORRIDORS = [
    {"corridor_id": "orr-sb-kr", "name": "Outer Ring Road (Silk Board - KR Puram)",
     "polyline": [[12.9177, 77.6238], [12.9260, 77.6760], [12.9560, 77.7010], [13.0010, 77.6960]]},
    {"corridor_id": "hosur", "name": "Hosur Road (Dairy Circle - Electronic City)",
     "polyline": [[12.9387, 77.6000], [12.9226, 77.6190], [12.9177, 77.6238], [12.9055, 77.6247], [12.8456, 77.6603]]},
    {"corridor_id": "bellary", "name": "Bellary Road (Mekhri Circle - Yelahanka)",
     "polyline": [[13.0147, 77.5800], [13.0358, 77.5970], [13.0700, 77.5950], [13.1007, 77.5963]]},
    {"corridor_id": "mysore", "name": "Mysore Road (Majestic - Kengeri)",
     "polyline": [[12.9770, 77.5720], [12.9560, 77.5470], [12.9420, 77.5290], [12.9170, 77.4830]]},
    {"corridor_id": "old-airport", "name": "Old Airport Road (Trinity - Marathahalli)",
     "polyline": [[12.9733, 77.6200], [12.9606, 77.6380], [12.9580, 77.6650], [12.9560, 77.7010]]},
    {"corridor_id": "tumkur", "name": "Tumkur Road (Yeshwanthpur - Nelamangala)",
     "polyline": [[13.0230, 77.5500], [13.0420, 77.5190], [13.0510, 77.5110], [13.0990, 77.4400]]},
    {"corridor_id": "bannerghatta", "name": "Bannerghatta Road (Dairy Circle - Gottigere)",
     "polyline": [[12.9387, 77.6000], [12.9178, 77.5995], [12.8960, 77.5990], [12.8570, 77.5780]]},
]

_M_PER_DEG = 111195.0
_KX = np.cos(np.radians(config.CITY_LAT))
_G = _seg_ids = _seg_m = None


def _xy(lat, lon):
    return np.asarray(lon) * _M_PER_DEG * _KX, np.asarray(lat) * _M_PER_DEG


def _pieces(polylines):
    """(n,4) array of x1,y1,x2,y2 in metres for every consecutive vertex pair."""
    return np.array([[*_xy(a[0], a[1]), *_xy(b[0], b[1])] for c in polylines for a, b in zip(c, c[1:])])


def _near(M, px, py, dx=0.0, dy=0.0):
    """Index and distance (m) of the nearest piece; pieces pointing against (dx,dy) lose any tie."""
    ax, ay, bx, by = M.T
    abx, aby = bx - ax, by - ay
    t = np.clip(((px - ax) * abx + (py - ay) * aby) / np.maximum(abx ** 2 + aby ** 2, 1e-9), 0, 1)
    d = np.hypot(px - ax - t * abx, py - ay - t * aby)
    i = int(np.argmin(d + 1e4 * ((abx * dx + aby * dy) < 0)))
    return i, float(d[i])


_CORR_M = {c["corridor_id"]: _pieces([c["polyline"]]) for c in CORRIDORS}


def set_graph(G):
    global _G, _seg_ids, _seg_m
    edges = [d for *_, d in G.edges(keys=True, data=True)]
    _G, _seg_m = G, _pieces([d["coords"] for d in edges])
    _seg_ids = [d["segment_id"] for d in edges for _ in range(len(d["coords"]) - 1)]


def get_graph():
    if _G is None:
        set_graph(gp.build_graph())
    return _G


def corridor_of(lat, lon):
    px, py = _xy(lat, lon)
    for cid, M in _CORR_M.items():
        if _near(M, px, py)[1] <= 300:
            return cid


def _bucket(t):
    return t.replace(minute=t.minute // 15 * 15, second=0, microsecond=0)


def _iso(t):
    return t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def process_traffic(s: Session, since_minutes: int = 30) -> int:
    try:
        get_graph()
        # start at a bucket boundary so a re-run rewrites whole buckets, not partial ones
        start = _bucket(utcnow() - timedelta(minutes=since_minutes))
        obs = s.scalars(select(BusObservation).where(BusObservation.timestamp >= start)
                        .order_by(BusObservation.bus_id, BusObservation.timestamp)).all()
        agg = defaultdict(lambda: {"v": [], "src": set(), "corr": None})
        for a, b in zip(obs, obs[1:]):
            dt = (b.timestamp - a.timestamp).total_seconds()
            if a.bus_id != b.bus_id or not 10 <= dt <= 300 or a.halted or b.halted:
                continue
            kph = float(gp._hav(a.lat, a.lon, b.lat, b.lon)) / dt * 3.6
            if kph > 80:
                continue
            (x1, y1), (x2, y2) = _xy(a.lat, a.lon), _xy(b.lat, b.lon)
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            i, d = _near(_seg_m, mx, my, x2 - x1, y2 - y1)
            if d > 50:
                continue
            g = agg[(_seg_ids[i], _bucket(b.timestamp))]
            g["v"].append(kph)
            g["src"].add(b.source)
            g["corr"] = g["corr"] or corridor_of((a.lat + b.lat) / 2, (a.lon + b.lon) / 2)
        for (sid, ts), g in agg.items():
            row = s.scalar(select(SegmentSpeed).where(SegmentSpeed.segment_id == sid, SegmentSpeed.timestamp == ts)) \
                or SegmentSpeed(segment_id=sid, timestamp=ts)
            row.corridor_id, row.speed_kph, row.n_samples = g["corr"], median(g["v"]), len(g["v"])
            row.source = "mock" if "mock" in g["src"] else "live"
            s.add(row)
        mode = "mock" if any("mock" in g["src"] for g in agg.values()) else "live"
        db.prune(s)
        db.mark_source(s, "traffic_processing", True, len(agg), mode=mode)
        s.commit()
        return len(agg)
    except Exception as e:
        log.exception("traffic processing failed")
        s.rollback()
        db.mark_source(s, "traffic_processing", False, error=str(e))
        s.commit()
        return 0


WATCH_EVERY_M = 2500  # < 2x bmtc.NEARBY_RADIUS_M, so every point of a watched route is inside some query circle
WATCH_TTL = timedelta(minutes=10)
MAX_WATCHED, MAX_WATCH_POINTS = 10, 20
# route_id -> (sample points, expires_at). shortcut: in-process only, so one backend worker; move to the DB for several
WATCHED: dict[str, tuple[list, datetime]] = {}


def _sample(coords, every_m):
    """Polyline vertices roughly every `every_m` metres, plus both ends."""
    out, run = [coords[0]], 0.0
    for a, b in zip(coords, coords[1:]):
        run += float(gp._hav(a[0], a[1], b[0], b[1]))
        if run >= every_m:
            out.append(b)
            run = 0.0
    if out[-1] != coords[-1]:
        out.append(coords[-1])
    return [tuple(p) for p in out]


def watched_points():
    """Sample points of every unexpired watched route; drops expired ones."""
    now = utcnow()
    for k, (_, exp) in list(WATCHED.items()):
        if exp <= now:
            WATCHED.pop(k, None)
    return [p for pts, _ in list(WATCHED.values()) for p in pts]


class WatchBody(BaseModel):
    route_id: str = Field(min_length=1, max_length=64)
    coords: list[tuple[float, float]] = Field(min_length=2, max_length=20000)


LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def service_only(request: Request, x_service_key: str | None = Header(None)):
    """Only the prediction service may add watched routes: anyone else could push real ambulance routes off the list."""
    if config.SERVICE_KEY:
        if not (x_service_key and hmac.compare_digest(x_service_key.encode(), config.SERVICE_KEY.encode())):
            raise HTTPException(403, "Service key required")
    elif (request.client.host if request.client else None) not in LOOPBACK:  # no key set: local development only
        raise HTTPException(403, "Set GP_SERVICE_KEY to accept route watches from other machines")


@router.post("/api/traffic/watch", dependencies=[Depends(service_only)])
def watch(b: WatchBody):
    """An emergency route: the BMTC collector also looks for buses along it until it expires. Re-post to extend."""
    if any(abs(la - config.CITY_LAT) > 0.5 or abs(lo - config.CITY_LON) > 0.5 for la, lo in b.coords):
        raise HTTPException(422, "coords must be in Bengaluru")
    pts = _sample(b.coords, WATCH_EVERY_M)
    if len(pts) > MAX_WATCH_POINTS:
        raise HTTPException(422, "route too long to watch")
    watched_points()
    if b.route_id not in WATCHED and len(WATCHED) >= MAX_WATCHED:
        # full: the newest route matters most (old ones are often abandoned previews), so drop the one expiring first
        WATCHED.pop(min(WATCHED, key=lambda k: WATCHED[k][1]))
    exp = utcnow() + WATCH_TTL
    WATCHED[b.route_id] = (pts, exp)
    return {"ok": True, "points": len(pts), "expires_at": _iso(exp)}


@router.get("/api/traffic/observations")
def observations(since: datetime, s: Session = Depends(get_db)):
    now = utcnow()
    since = since.replace(tzinfo=timezone.utc) if since.tzinfo is None else since
    since = max(since, now - timedelta(days=30))
    rows = s.scalars(select(SegmentSpeed).where(SegmentSpeed.timestamp >= since)
                     .order_by(SegmentSpeed.timestamp)).all()
    # any mock row taints the batch: consumers must not present it as live
    return {"generated_at": _iso(now), "source": "mock" if any(r.source == "mock" for r in rows) else "live", "observations": [
        {"segment_id": r.segment_id, "timestamp": _iso(r.timestamp), "speed_kph": r.speed_kph,
         "n_samples": int(r.n_samples)} for r in rows]}


@router.get("/api/traffic/corridors")
def corridors(s: Session = Depends(get_db)):
    now = utcnow()
    recent = s.scalars(select(BusObservation).where(BusObservation.timestamp >= now - timedelta(minutes=15))).all()
    buses = defaultdict(set)
    for o in recent:
        cid = corridor_of(o.lat, o.lon)
        if cid:
            buses[cid].add(o.bus_id)
    out = []
    for c in CORRIDORS:
        cid = c["corridor_id"]
        latest = s.scalar(select(func.max(SegmentSpeed.timestamp)).where(SegmentSpeed.corridor_id == cid))
        rows = s.scalars(select(SegmentSpeed).where(SegmentSpeed.corridor_id == cid,
                                                    SegmentSpeed.timestamp == latest)).all() if latest else []
        n = sum(r.n_samples for r in rows)
        out.append({"corridor_id": cid, "name": c["name"],
                    "speed_kph": sum(r.speed_kph * r.n_samples for r in rows) / n if n else None,
                    "n_samples": n, "n_buses": len(buses[cid]),
                    "updated_at": _iso(latest) if latest else None,
                    "source": ("mock" if any(r.source == "mock" for r in rows) else "live") if rows else None})
    return {"generated_at": _iso(now), "corridors": out}
