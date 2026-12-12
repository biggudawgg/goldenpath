"""BMTC bus positions: unofficial Namma BMTC API when configured, otherwise simulated (MOCK) buses.

BMTC has no official public API. The live endpoints below come from the community OpenAPI spec
https://github.com/Vonter/open-bmtc (api/bmtc.yaml); use at your own risk, they may change or vanish.
Set BMTC_BASE_URL=https://bmtcmobileapistaging.amnex.com/WebAPI to try it (untested against the real server).
"""
import json
import logging
import math
import random
from datetime import datetime, timedelta, timezone

import httpx
import networkx as nx
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend import config, db
from backend.db import BusObservation, utcnow
from backend.traffic import CORRIDORS, _M_PER_DEG, _KX, get_graph
from goldenpath.graph import nearest_node

log = logging.getLogger(__name__)
IST = timezone(timedelta(hours=5, minutes=30))
ROUTE_SEARCH = "/SearchRoute_v2"          # {"routetext": "500-d"} -> data[].routeno, routeparentid
ROUTE_LIVE = "/SearchByRouteDetails_v4"   # {"routeid": <routeparentid>, "servicetypeid": 0} -> up/down.data[].vehicleDetails[]
BUSES_PER_CORRIDOR = 4


def fetch_live(route_ids) -> list[dict]:
    """Live vehicles on the given BMTC route numbers via the unofficial API."""
    def post(path, body):
        r = httpx.post(config.BMTC_BASE_URL.rstrip("/") + path, json=body, timeout=10)
        r.raise_for_status()
        return json.loads(r.text)  # served as text/plain

    buses, errors = {}, 0
    for rid in route_ids:
        try:
            hits = [d for d in post(ROUTE_SEARCH, {"routetext": rid})["data"] if d["routeno"].lower() == rid.lower()]
            data = post(ROUTE_LIVE, {"routeid": hits[0]["routeparentid"], "servicetypeid": 0})
            for direction in ("up", "down"):
                for stop in data.get(direction, {}).get("data", []):
                    for v in stop.get("vehicleDetails") or []:
                        ts = datetime.strptime(v["lastrefreshon"], "%d-%m-%Y %H:%M:%S").replace(tzinfo=IST)
                        # the API has no halted flag
                        buses[str(v["vehicleid"])] = dict(
                            bus_id=str(v["vehicleid"]), route_id=rid, lat=float(v["centerlat"]), lon=float(v["centerlong"]),
                            timestamp=ts.astimezone(timezone.utc), halted=False)
        except Exception as e:
            errors += 1
            log.warning("BMTC live fetch failed for route %s: %s", rid, e)
    if errors == len(route_ids):
        raise RuntimeError("BMTC live fetch failed for every route")
    return list(buses.values())


_road_cache = {}


def _road_polyline(c):
    """Corridor waypoints joined by shortest road paths, so mock pings land on real segments (else map-matching drops them)."""
    G = get_graph()
    key = (id(G), c["corridor_id"])
    if key not in _road_cache:
        pts = []
        nodes = [nearest_node(G, la, lo) for la, lo in c["polyline"]]
        try:
            for a, b in zip(nodes, nodes[1:]):
                path = nx.shortest_path(G, a, b, weight="length")
                for u, v in zip(path, path[1:]):
                    d = min(G[u][v].values(), key=lambda e: e["length"])
                    pts.extend(d["coords"] if not pts else d["coords"][1:])
        except nx.NetworkXNoPath:
            pts = c["polyline"]
        _road_cache[key] = pts if len(pts) >= 2 else c["polyline"]
    return _road_cache[key]


def fetch_mock() -> list[dict]:
    """MOCK: simulated buses ping-ponging along each corridor polyline; not real BMTC data."""
    now = utcnow()
    ist_hour = now.astimezone(IST).hour
    rush = 8 <= ist_hour < 11 or 17 <= ist_hour < 21
    lo, hi = (12, 20) if rush else (25, 35)
    out = []
    for c in CORRIDORS:
        pts = [(la * _M_PER_DEG, lo_ * _M_PER_DEG * _KX) for la, lo_ in _road_polyline(c)]
        pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]  # zero-length legs break f = s / n
        lens = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
        total = sum(lens)
        for k in range(BUSES_PER_CORRIDOR):
            bus_id = f"MOCK-{c['corridor_id']}-{k}"
            rng = random.Random(bus_id)
            kph = lo + (hi - lo) * rng.random()
            s = (k * total / BUSES_PER_CORRIDOR + kph / 3.6 * now.timestamp()) % (2 * total)
            s = 2 * total - s if s > total else s  # bounce at the ends
            for (a, b), n in zip(zip(pts, pts[1:]), lens):
                if s <= n:
                    break
                s -= n
            f = s / n
            noise = lambda: random.gauss(0, 4)  # metres
            y = a[0] + (b[0] - a[0]) * f + noise()
            x = a[1] + (b[1] - a[1]) * f + noise()
            out.append(dict(bus_id=bus_id, route_id=c["route_ids"][k % len(c["route_ids"])], lat=y / _M_PER_DEG,
                            lon=x / _M_PER_DEG / _KX, timestamp=now, halted=random.random() < 0.05))
    return out


def collect_bmtc(s: Session) -> int:
    rows, mode = [], "mock"
    if config.BMTC_MODE != "mock" and config.BMTC_BASE_URL:
        try:
            rows, mode = fetch_live([r for c in CORRIDORS for r in c["route_ids"]]), "live"
        except Exception as e:
            log.warning("BMTC live fetch failed, using mock: %s", e)
    if mode == "mock":
        rows = fetch_mock()
    seen = set(s.execute(select(BusObservation.bus_id, BusObservation.timestamp).where(
        BusObservation.bus_id.in_({r["bus_id"] for r in rows}),
        BusObservation.timestamp.in_({r["timestamp"] for r in rows}))).all())
    new = []
    for r in rows:
        if (r["bus_id"], r["timestamp"]) not in seen:
            seen.add((r["bus_id"], r["timestamp"]))
            new.append(BusObservation(**r, source=mode))
    s.add_all(new)
    db.mark_source(s, "bmtc", True, len(new), mode=mode)
    s.commit()
    return len(new)
