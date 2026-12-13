"""Prediction + routing API for the vehicle page (docs/CONTRACTS.md §2).

Run: .venv\\Scripts\\python.exe -m uvicorn goldenpath.service:app --port 8001
Env: GP_BACKEND_URL (Person 1 backend; unset = simulated feed), GP_OFFLINE=1 (synthetic graph, no OSM download).
"""
import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Annotated

import networkx as nx
import numpy as np
import pandas as pd
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from goldenpath import graph, hospitals, prediction, routing, sources
from goldenpath.web import harden

log = logging.getLogger("goldenpath")
HORIZONS = [0, 15, 30, 45, 60]
STALE_AFTER = timedelta(minutes=15)
REFRESH_S = 60
MAX_SNAP_M = 5000  # main roads only: half of the city is <0.5 km from one, its fringe up to ~4 km; beyond 5 km is another place or a bad fix
MAX_ROUTES = 1000  # stored route requests; the least recently used are dropped

S = {}  # process state: graph, model, latest predictions, stored route requests


def _simulated_recent(now):
    """Simulated 'live' feed: yesterday's same hour from simulated history, shifted to now. Labelled simulated."""
    h = S["history"]
    lo, hi = now - timedelta(days=1, minutes=60), now - timedelta(days=1)
    recent = h[(h.timestamp > lo) & (h.timestamp <= hi)].copy()
    recent["timestamp"] += timedelta(days=1)
    rain = float(recent["rain_mm_h"].iloc[-1]) if len(recent) else 0.0
    return recent, {"rain_mm_h": rain, "source": "simulated", "timestamp": now.isoformat()}


def refresh():
    """Pull fresh traffic + weather, recompute predictions for every horizon."""
    now = sources.now()
    if sources.live_enabled():
        try:
            recent = sources.fetch_observations(now - timedelta(minutes=60))
            # an empty batch means predictions rest on the model alone: not live
            data_source = "simulated" if recent.attrs.get("source") == "mock" else "live" if len(recent) else "historical"
            # backend stamps after our `now` (and clocks skew); predict() drops "future" rows, so clip
            recent["timestamp"] = recent["timestamp"].clip(upper=now)
            weather = sources.fetch_weather()
        except Exception as e:  # backend down: keep serving, but say so
            log.warning("backend fetch failed: %s", e)
            recent, weather, data_source = sources_empty(), S.get("weather", {"rain_mm_h": 0.0}), "historical"
    else:
        recent, weather = _simulated_recent(now)
        data_source = "simulated"
    rain = float(weather.get("rain_mm_h") or 0.0)
    preds = {h: S["model"].predict(S["G"], recent, now, h, rain).set_index("segment_id") for h in HORIZONS}
    newest = recent["timestamp"].max() if len(recent) else None
    speeds = {h: p["speed_kph"].astype(float).to_dict() for h, p in preds.items()}  # routing looks up ~10k a request; .at is slow
    S.update(preds=preds, speeds=speeds, weather=weather, data_source=data_source, last_update=now,
             stale=newest is None or pd.isna(newest) or now - newest > STALE_AFTER)


def sources_empty():
    return pd.DataFrame(columns=sources.OBS_COLS + ["rain_mm_h"])


def load():
    offline = os.environ.get("GP_OFFLINE") == "1"
    G = graph.build_graph(offline=offline)
    graph.mark_delays(G, graph.level_crossings(G, offline=offline))
    if sources.live_enabled():
        try:
            history = sources.fetch_observations(sources.history_window())
        except Exception as e:
            log.warning("no backend history (%s); training on simulated history", e)
            history = None
    else:
        history = None
    # need several days: evaluate() holds out 2 and the model learns time-of-day patterns
    simulated = history is None or history.empty or history["timestamp"].max() - history["timestamp"].min() < timedelta(days=3)
    if simulated:
        if history is not None and not history.empty:
            log.warning("backend history spans < 3 days; training on simulated history")
        # shortcut: 4 days keeps the real ~15k-segment graph within memory; use real Person 1 history when available
        history = prediction.simulate_history(G, days=4)
        # anchor simulated history so it ends now (simulator's own dates are arbitrary)
        history["timestamp"] += sources.now().replace(second=0, microsecond=0) - history["timestamp"].max()
    model = prediction.GraphPredictor()
    model.fit(G, history)
    metrics = prediction.evaluate(G, history)
    S.update(G=G, seg=graph.segment_index(G), hospitals=_place_hospitals(G, offline), history=history, model=model, routes={},
             metrics={**metrics, "trained_at": sources.now().isoformat(),
                      "data_source": "simulated" if simulated else "historical"})
    refresh()


async def _refresher():
    while True:
        await asyncio.sleep(REFRESH_S)
        try:
            await asyncio.to_thread(refresh)
        except Exception:
            log.exception("refresh failed")


@asynccontextmanager
async def lifespan(app):
    await asyncio.to_thread(load)
    task = asyncio.create_task(_refresher())
    yield
    task.cancel()


app = harden(FastAPI(title="GoldenPath prediction & routing", lifespan=lifespan))
# browsers may call this only from the vehicle page (same origin behind the proxy needs no CORS at all)
CORS_ORIGINS = [o for o in os.environ.get("GP_CORS_ORIGINS", "http://localhost:5173,http://localhost:4173").split(",") if o]
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["GET", "POST"], allow_headers=["Content-Type"])


def _meta():
    return {"generated_at": S["last_update"].isoformat(), "data_source": S["data_source"], "stale": bool(S["stale"])}


@app.get("/v1/health")
def health():
    G = S["G"]
    return {"status": "ok", "graph_source": G.graph.get("source"), "nodes": G.number_of_nodes(),
            "edges": G.number_of_edges(), "data_source": S["data_source"], "last_update": S["last_update"].isoformat()}


def _in_bbox(coords, bbox):
    s, w, n, e = bbox
    return any(s <= lat <= n and w <= lon <= e for lat, lon in coords)


@app.get("/v1/heatmap")
def heatmap(horizon_min: int = Query(0), bbox: str | None = None, hide_grey: bool = False):
    if horizon_min not in HORIZONS:
        raise HTTPException(422, f"horizon_min must be one of {HORIZONS}")
    try:
        box = [float(x) for x in bbox.split(",")] if bbox else None
    except ValueError:
        box = []
    if box is not None and len(box) != 4:
        raise HTTPException(422, "bbox must be s,w,n,e")
    p, ts = S["preds"][horizon_min], (S["last_update"] + timedelta(minutes=horizon_min)).isoformat()
    segs = []
    for _, _, d in S["G"].edges(data=True):
        if box and not _in_bbox(d["coords"], box):
            continue
        r = p.loc[d["segment_id"]]
        if hide_grey and r.level == "grey":
            continue
        segs.append({"segment_id": d["segment_id"], "coords": [[round(a, 5), round(b, 5)] for a, b in d["coords"]],
                     "speed_kph": round(float(r.speed_kph), 1), "free_flow_kph": float(r.free_flow_kph),
                     "level": r.level, "confidence": round(float(r.confidence), 2), "timestamp": ts})
    return {**_meta(), "horizon_min": horizon_min, "segments": segs}


LatLon = tuple[Annotated[float, Field(ge=-90, le=90)], Annotated[float, Field(ge=-180, le=180)]]


class RouteRequest(BaseModel):
    origin: LatLon
    destination: LatLon
    depart_at: str | None = None
    vehicle_type: str = "ambulance"
    alternatives: int = Field(3, ge=1, le=5)
    avoid_flood: bool = True


def _speed_fn(seg, minutes):
    h = min(HORIZONS, key=lambda x: abs(x - minutes))
    return S["speeds"][h][seg]


def _snap(G, point, what):
    """Nearest graph node, or 422 if the point is off the mapped network (e.g. a bad GPS fix or another city)."""
    n = graph.nearest_node(G, *point)
    m = float(graph._hav(point[0], point[1], G.nodes[n]["y"], G.nodes[n]["x"]))
    if m > MAX_SNAP_M:
        raise HTTPException(422, f"{what} is {m / 1000:.1f} km from the nearest mapped road, outside coverage")
    return n


def _remember(rid, entry):
    S["routes"].pop(rid, None)  # re-insert: dict order is the eviction order
    S["routes"][rid] = entry
    while len(S["routes"]) > MAX_ROUTES:
        S["routes"].pop(next(iter(S["routes"])))


def _road_at_end(G, segment_ids):
    """Name of the road the route arrives on, so the crew sees more than coordinates; None if unnamed."""
    for sid in reversed(segment_ids[-3:]):
        if name := G.edges[S["seg"][sid]].get("name"):
            return name
    return None


def _solve(rid, req: RouteRequest):
    G = S["G"]
    o = _snap(G, req.origin, "Start")
    d = _snap(G, req.destination, "Destination")
    rain = float(S["weather"].get("rain_mm_h") or 0.0)
    routes = routing.find_routes(G, o, d, _speed_fn, k=req.alternatives, avoid_flood=req.avoid_flood, rain_mm_h=rain)
    if not routes:
        raise HTTPException(404, "No route between these points on the road network")
    for i, r in enumerate(routes):
        r.update(route_id=f"{rid}_{i}", rank=i)
    ref = routing.reference_route(G, o, d, _speed_fn)
    return {**_meta(), "route_request_id": rid, "weather": {"rain_mm_h": rain},
            "destination_road": _road_at_end(G, routes[0]["segment_ids"]),
            "best": routes[0], "alternatives": routes[1:],
            "reference": {"label": "shortest distance", "eta_s": ref["eta_s"], "distance_m": ref["distance_m"]},
            "time_saved_s": max(0.0, ref["eta_s"] - routes[0]["eta_s"])}


def _watch(rid, best):
    """Live buses along the route feed its segments' speeds; routing still works if the backend refuses."""
    if sources.live_enabled():
        try:
            sources.watch_route(rid, best["coords"])
        except Exception as e:
            log.warning("route watch failed for %s: %s", rid, e)


@app.post("/v1/route")
def route(req: RouteRequest, background: BackgroundTasks):
    rid = "r_" + uuid.uuid4().hex[:8]
    out = _solve(rid, req)
    _remember(rid, (req, out["best"]["segment_ids"], out["best"]["route_id"]))
    background.add_task(_watch, rid, out["best"])  # after the response: the crew must not wait on the backend
    return out


def _same_road(prev, new):
    """True if `new` is the rest of `prev`: the vehicle moved along it. Its first segment may differ after re-snapping."""
    tail = new[1:]
    return len(tail) <= len(prev) and prev[len(prev) - len(tail):] == tail


@app.get("/v1/route/{rid}")
def reroute(rid: str, background: BackgroundTasks,
            from_lat: float | None = Query(None, ge=-90, le=90), from_lon: float | None = Query(None, ge=-180, le=180)):
    if rid not in S["routes"]:
        raise HTTPException(404, "Unknown route_request_id")
    req, prev_segs, prev_id = S["routes"][rid]
    if (from_lat is None) != (from_lon is None):
        raise HTTPException(422, "from_lat and from_lon go together")
    if from_lat is not None:  # the vehicle moved: re-plan from where it is now
        req = req.model_copy(update={"origin": (from_lat, from_lon)})
    out = _solve(rid, req)
    _remember(rid, (req, out["best"]["segment_ids"], out["best"]["route_id"]))
    background.add_task(_watch, rid, out["best"])
    return {**out, "changed": not _same_road(prev_segs, out["best"]["segment_ids"]), "previous_best_route_id": prev_id}


@app.get("/v1/model/metrics")
def metrics():
    return S["metrics"]


# --- hospitals ------------------------------------------------------------------------------------------------

def _place_hospitals(G, offline):
    """OSM hospitals snapped to the road graph; ones off the mapped network can't be routed to, so they're dropped."""
    if G.graph.get("source") != "osm":  # the synthetic grid is not Bengaluru: real hospitals would land on fake roads
        return []
    ids = list(G.nodes)
    ys = np.array([G.nodes[i]["y"] for i in ids])
    xs = np.array([G.nodes[i]["x"] for i in ids])
    out = []
    for h in hospitals.load_osm((xs.min(), ys.min(), xs.max(), ys.max()), offline=offline):
        dist = graph._hav(h["lat"], h["lon"], ys, xs)
        i = int(np.argmin(dist))
        if dist[i] <= MAX_SNAP_M:
            out.append({**h, "node": ids[i]})
    log.info("%d hospitals on the road network", len(out))
    return out


_verified_cache = {"mtime": None, "data": {}}


def _verified():
    """People-verified facts, re-read whenever the file changes (no restart after `python -m goldenpath.hospitals`)."""
    try:
        m = os.stat(hospitals.VERIFIED).st_mtime
    except OSError:
        m = None
    if m != _verified_cache["mtime"]:
        _verified_cache.update(mtime=m, data=hospitals.load_verified(hospitals.VERIFIED))
    return _verified_cache["data"]


def _etas_from(G, origin):
    """Predicted seconds from origin to every node within an hour: one Dijkstra pass, same costs as routing."""
    def w(u, v, ed):
        return min(d["length"] / (routing._speed(d, _speed_fn, 0) / 3.6) + d.get("delay_s", 0.0) for d in ed.values()) \
            + G.nodes[v].get("delay_s", 0.0)
    return nx.single_source_dijkstra_path_length(G, origin, cutoff=3600, weight=w)


def _hospital_out(h, v, etas=None):
    out = hospitals.merge(h, v.get(h["id"]))
    e = out["entrance"]  # where the ambulance stops; may be verified while the service runs
    out["destination"] = [e["lat"], e["lon"]] if e else [h["lat"], h["lon"]]
    if etas is not None:
        out["eta_s"] = etas.get(graph.nearest_node(S["G"], *out["destination"]) if e else h["node"])
    return out


@app.get("/v1/hospitals")
def hospitals_near(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180),
                   needs: str = "", limit: int = Query(20, ge=1, le=100)):
    """Hospitals sorted by predicted travel time from (lat, lon); `needs` = comma-separated facilities that must be
    available (verified, or unverified from OSM: each answer says which)."""
    want = [n for n in needs.split(",") if n]
    bad = [n for n in want if n not in hospitals.FACILITIES and n not in hospitals.SCHEMES]
    if bad:
        raise HTTPException(422, f"unknown needs {bad}; use {', '.join([*hospitals.FACILITIES, *hospitals.SCHEMES])}")
    G = S["G"]
    etas = _etas_from(G, _snap(G, (lat, lon), "Start"))
    v = _verified()
    rows = []
    for h in S["hospitals"]:
        out = _hospital_out(h, v, etas)
        facts = {**out["facilities"], **out["schemes"]}
        if out["eta_s"] is not None and all(facts[n]["available"] is True for n in want):  # None: over an hour away
            rows.append(out)
    rows.sort(key=lambda r: r["eta_s"])
    return {**_meta(), "facilities": hospitals.FACILITIES, "schemes": hospitals.SCHEMES, "hospitals": rows[:limit]}


@app.get("/v1/hospitals/{hid}")
def hospital(hid: str, lat: float | None = Query(None, ge=-90, le=90), lon: float | None = Query(None, ge=-180, le=180)):
    h = next((h for h in S["hospitals"] if h["id"] == hid), None)
    if h is None:
        raise HTTPException(404, "Unknown hospital")
    if (lat is None) != (lon is None):
        raise HTTPException(422, "lat and lon go together")
    etas = _etas_from(S["G"], _snap(S["G"], (lat, lon), "Start")) if lat is not None else None
    return {**_meta(), "facilities": hospitals.FACILITIES, "schemes": hospitals.SCHEMES, "hospital": _hospital_out(h, _verified(), etas)}


@app.get("/v1/segments/nearest")
def segment_nearest(lat: float, lon: float):
    return {"segment_id": graph.nearest_segment(S["G"], lat, lon)}


@app.get("/v1/segments")
def segments_geojson():
    """All segments as GeoJSON, for Person 1's map-matching."""
    feats = [{"type": "Feature", "properties": {"segment_id": d["segment_id"], "name": d.get("name"),
                                                "free_flow_kph": d["free_flow_kph"]},
              "geometry": {"type": "LineString", "coordinates": [[lon, lat] for lat, lon in d["coords"]]}}
             for _, _, d in S["G"].edges(data=True)]
    return {"type": "FeatureCollection", "features": feats}
