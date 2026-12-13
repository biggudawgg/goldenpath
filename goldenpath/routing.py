"""Time-dependent, flood-aware k-alternative routing for emergency vehicles."""
from typing import Callable

import networkx as nx

SpeedFn = Callable[[str, float], float]  # (segment_id, minutes_from_departure) -> kph
EMERGENCY_SPEED_FACTOR = 1.2
FLOOD_RAIN_MM_H = 5.0
CONGESTED_RATIO = 0.5
MIN_KPH = 3.0


def _speed(d, speed_fn, minutes, rain_mm_h=0.0):
    ff = d["free_flow_kph"]
    v = speed_fn(d["segment_id"], minutes) * max(0.5, 1 - 0.03 * rain_mm_h)
    return max(MIN_KPH, min(v * EMERGENCY_SPEED_FACTOR, ff))


def _best(G, u, v, w):
    """Min-weight parallel edge (key, data) from u to v; w(data) may be None (hidden)."""
    c = [(x, k, d) for k, d in G[u][v].items() if (x := w(d)) is not None]
    x, k, d = min(c, key=lambda t: t[0])
    return k, d


def travel_time_along(G, path_edges, speed_fn, rain_mm_h=0):
    """path_edges: [(u, v, key)]. Returns (eta_s, per_segment_s); speed looked up at arrival minute.
    Each segment's time includes its expected stops: a level crossing on it, a signal at its end (graph.mark_delays)."""
    t, per = 0.0, []
    for u, v, k in path_edges:
        d = G[u][v][k]
        s = d["length"] / (_speed(d, speed_fn, t / 60, rain_mm_h) / 3.6) + d.get("delay_s", 0.0) + G.nodes[v].get("delay_s", 0.0)
        per.append(s)
        t += s
    return t, per


def _path(G, o, d, weight_of, node_delay=False):
    """Dijkstra with per-edge weight_of(data)->float|None, plus each end node's delay_s when weights are seconds
    (edge delays are weight_of's to add).
    Returns [(u,v,key)] or None."""
    def w(u, v, ed):
        xs = [x for x in map(weight_of, ed.values()) if x is not None]
        return min(xs) + (G.nodes[v].get("delay_s", 0.0) if node_delay else 0.0) if xs else None
    try:
        nodes = nx.dijkstra_path(G, o, d, weight=w)
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None
    return [(u, v, _best(G, u, v, weight_of)[0]) for u, v in zip(nodes, nodes[1:])]


def _score(G, edges, speed_fn, rain):
    eta, _ = travel_time_along(G, edges, speed_fn, rain)
    ds = [G[u][v][k] for u, v, k in edges]
    ends = [G.nodes[v] for _, v, _ in edges]
    return {"segment_ids": [d["segment_id"] for d in ds],
            "coords": [c for d in ds for c in d["coords"]],
            "eta_s": eta, "distance_m": sum(d["length"] for d in ds),
            "signals": sum(bool(n.get("signal")) for n in ends), "level_crossings": sum(d.get("crossings", 0) for d in ds),
            "feasible": True, "reasons": []}, ds


def reference_route(G, o, d, speed_fn, rain_mm_h=0):
    edges = _path(G, o, d, lambda e: e["length"])
    return _score(G, edges, speed_fn, rain_mm_h)[0] if edges is not None else None


def find_routes(G, origin_node, dest_node, speed_fn, k=3, avoid_flood=True, rain_mm_h=0):
    if origin_node == dest_node:  # vehicle is at the destination: one empty route, not k duplicates
        r, _ = _score(G, [], speed_fn, 0)
        return [{**r, "extra_time_s": 0.0, "reasons": ["Already at the destination"]}]
    flood = avoid_flood and rain_mm_h >= FLOOD_RAIN_MM_H
    pen: dict[str, float] = {}

    def cands(block_flood):
        out, seen = [], []
        for _ in range(k + 3):
            def wt(e):
                if block_flood and e["flood_prone"]:
                    return None
                sid = e["segment_id"]
                return e["length"] / (_speed(e, speed_fn, 0) / 3.6) * pen.get(sid, 1.0) + e.get("delay_s", 0.0)
            edges = _path(G, origin_node, dest_node, wt, node_delay=True)
            if edges is None:
                break
            ids = [G[u][v][key]["segment_id"] for u, v, key in edges]
            if not any(len(set(ids) & set(s)) / max(len(ids), 1) > 0.8 for s in seen):
                seen.append(ids)
                out.append(edges)
                if len(out) == k:
                    break
            for i in ids:
                pen[i] = pen.get(i, 1.0) * 1.5
        return out

    cs, warn = cands(flood), False
    if not cs and flood:
        pen.clear()
        cs, warn = cands(False), True
    if not cs:
        return []

    # rain here only gates flood avoidance; speed_fn (the predictor) already prices rain into speeds
    routes = []
    for e in cs:
        r, ds = _score(G, e, speed_fn, 0)
        r["_ds"] = ds
        routes.append(r)
    routes.sort(key=lambda r: r["eta_s"])
    ref = reference_route(G, origin_node, dest_node, speed_fn)
    ref_ids = set(ref["segment_ids"])
    ref_ds = [G[u][v][kk] for u, v, kk in _path(G, origin_node, dest_node, lambda e: e["length"])]
    best = routes[0]["eta_s"]
    for i, r in enumerate(routes):
        ds, mine = r.pop("_ds"), set(r["segment_ids"])
        r["extra_time_s"] = r["eta_s"] - best
        why = []
        if i == 0:
            why.append(f"Fastest predicted ETA ({r['eta_s'] / 60:.1f} min)")
        else:
            why.append(f"{r['extra_time_s'] / 60:.1f} min slower than fastest, different roads")
        cong = [d for d in ref_ds if d["segment_id"] not in mine
                and _speed(d, speed_fn, 0) < CONGESTED_RATIO * d["free_flow_kph"] * EMERGENCY_SPEED_FACTOR]
        if cong:
            nm = next((d.get("name") for d in cong if d.get("name")), None)
            why.append(f"Avoids {len(cong)} congested segments" + (f" on {nm}" if nm else ""))
        fl = [d for d in ref_ds if d["flood_prone"] and d["segment_id"] not in mine]
        if flood and fl:
            nm = next((d.get("name") for d in fl if d.get("name")), "a flood-prone segment")
            why.append(f"Avoids flood-prone road {nm} during rain {rain_mm_h:g} mm/h")
        gain = ref["eta_s"] - r["eta_s"]
        if len(why) < 3 and gain >= 30:
            why.append(f"{gain / 60:.1f} min faster than shortest-distance route")
        if warn:
            r["feasible"] = True
            why = ["WARNING: no route avoids flood-prone roads; this route crosses them"] + why[:2]
        r["reasons"] = why[:3]
    return routes
