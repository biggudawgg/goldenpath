"""Road graph: OSM (osmnx) with a synthetic offline fallback."""
import json
import os
import re

import networkx as nx
import numpy as np
import osmnx as ox

PLACE = "Bengaluru, Karnataka, India"
FILTER = ('["highway"~"motorway|trunk|primary|secondary|tertiary|'
          'motorway_link|trunk_link|primary_link|secondary_link|tertiary_link"]')

# Default free-flow speeds (kph) by OSM highway class; used when maxspeed is missing.
DEFAULT_KPH = {"motorway": 80, "trunk": 60, "primary": 50, "secondary": 40, "tertiary": 30}

# Hand-picked from widely reported Bengaluru waterlogging hotspots (news / BBMP lists); matched
# case-insensitively as substrings of the OSM edge `name`. Not exhaustive.
FLOOD_PRONE = ["silk board", "hebbal", "outer ring road", "bellandur", "kr puram", "iblur", "marathahalli"]

# Expected stop delays added to ETAs. Where signals and crossings are comes from OSM; how long they cost is an
# ASSUMPTION, not measured: tune when real trip times are available.
SIGNAL_DELAY_S = 10.0  # an emergency vehicle slows and clears the junction
CROSSING_DELAY_S = 45.0  # level-crossing gates close for passing trains; expected wait, averaged over open and closed


def _first(v):
    return v[0] if isinstance(v, list) and v else v


def _speed(maxspeed, hw):
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*(mph)?", str(_first(maxspeed or "")))
    if m:
        return float(m.group(1)) * (1.609 if m.group(2) else 1)
    return float(DEFAULT_KPH.get(hw.replace("_link", ""), 30))


def _flood(name):
    names = name if isinstance(name, list) else [name or ""]
    return any(f in str(n).lower() for n in names for f in FLOOD_PRONE)


def _annotate(G):
    """Reduce every edge to the contract attrs (also keeps the cache small)."""
    for u, v, k, d in G.edges(keys=True, data=True):
        hw = str(_first(d.get("highway", "tertiary")))
        geom = d.get("geometry")
        coords = ([[y, x] for x, y in geom.coords] if geom is not None else
                  [[G.nodes[u]["y"], G.nodes[u]["x"]], [G.nodes[v]["y"], G.nodes[v]["x"]]])
        new = dict(segment_id=f"{u}-{v}-{k}", length=float(d["length"]),
                   free_flow_kph=_speed(d.get("maxspeed"), hw), highway=hw,
                   coords=coords, flood_prone=_flood(d.get("name")), name=str(_first(d.get("name", ""))))
        d.clear()
        d.update(new)
    return G


def _save(G, path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    H = G.copy()
    for *_, d in H.edges(keys=True, data=True):
        d["coords"] = json.dumps(d["coords"])  # graphml only stores scalars
    ox.save_graphml(H, path)


def _load(path):
    G = ox.load_graphml(path)  # converts node x/y to float, edge ids to int
    for *_, d in G.edges(keys=True, data=True):
        d["length"] = float(d["length"])
        d["free_flow_kph"] = float(d["free_flow_kph"])
        d["flood_prone"] = str(d["flood_prone"]).lower() == "true"
        if isinstance(d["coords"], str):  # osmnx may already have parsed list-looking strings
            d["coords"] = json.loads(d["coords"])
    return G


def level_crossings(G, cache_path="data/level_crossings_osm.json", offline=False):
    """[lat, lon] of OSM railway=level_crossing nodes in the graph's area. Cached; empty if unavailable."""
    if os.path.exists(cache_path):
        with open(cache_path) as f:
            return json.load(f)
    if offline or G.graph.get("source") != "osm":
        return []
    ys = [d["y"] for _, d in G.nodes(data=True)]
    xs = [d["x"] for _, d in G.nodes(data=True)]
    try:
        f = ox.features_from_bbox((min(xs), min(ys), max(xs), max(ys)), {"railway": "level_crossing"})
    except Exception as e:  # no network: route without them, retry next start
        print(f"graph: no level crossings ({type(e).__name__}: {e})")
        return []
    pts = [[round(g.y, 7), round(g.x, 7)] for g in f.geometry if g.geom_type == "Point"]
    os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
    with open(cache_path, "w") as fh:
        json.dump(pts, fh)
    return pts


CROSSING_MATCH_M = 2  # the crossing is a vertex of its own road; a wider match also caught roads bridging over it


def mark_delays(G, crossings=()):
    """Expected stop delays routing adds: `delay_s` on junction nodes with traffic signals (OSM highway tag), and on
    segments carrying a level crossing (crossings sit mid-segment: the simplified graph keeps only junctions)."""
    for _, d in G.nodes(data=True):
        d["signal"] = d.get("highway") == "traffic_signals"
        d["delay_s"] = SIGNAL_DELAY_S * d["signal"]
    edges = list(G.edges(keys=True, data=True))
    owner = np.repeat(np.arange(len(edges)), [len(d["coords"]) for *_, d in edges])
    pts = np.array([c for *_, d in edges for c in d["coords"]], float).reshape(-1, 2)
    hits = np.zeros(len(edges), int)
    for lat, lon in crossings:
        near = np.unique(owner[_hav(lat, lon, pts[:, 0], pts[:, 1]) <= CROSSING_MATCH_M])
        hits[near] += 1
    for (*_, d), n in zip(edges, hits):
        d["crossings"] = int(n)
        d["delay_s"] = CROSSING_DELAY_S * int(n)
    return G


def build_graph(cache_path="data/bengaluru_drive.graphml", offline=False):
    if os.path.exists(cache_path):
        G = _load(cache_path)
    else:
        try:
            if offline:
                raise RuntimeError("offline and no cache")
            G = _annotate(ox.graph_from_place(PLACE, custom_filter=FILTER, simplify=True))
            _save(G, cache_path)
        except Exception as e:
            print(f"graph: falling back to synthetic ({type(e).__name__}: {e})")
            G = synthetic_graph()
            G.graph["source"] = "synthetic"
            return G
    G.graph["source"] = "osm"
    return G


def synthetic_graph(n=20, center=(12.9716, 77.5946)):
    """Deterministic n x n bidirectional grid (~500 m spacing); no network access."""
    lat0, lon0 = center
    dlat, dlon = 0.0045, 0.0046
    G = nx.MultiDiGraph(source="synthetic", crs="EPSG:4326")
    nid = lambda i, j: i * n + j + 1
    for i in range(n):
        for j in range(n):
            G.add_node(nid(i, j), y=lat0 + (i - n / 2) * dlat, x=lon0 + (j - n / 2) * dlon)
    for i in range(n):
        for j in range(n):
            for di, dj in ((0, 1), (1, 0)):
                a, b = nid(i, j), (nid(i + di, j + dj) if i + di < n and j + dj < n else None)
                if b is None:
                    continue
                # every 5th row/col is an arterial; the rest is tertiary, with a few variants
                line = i if dj else j
                hw = ("primary" if line % 5 == 0 else "secondary" if line % 5 == 2 else
                      "trunk" if line == n - 1 else "tertiary")
                for u, v in ((a, b), (b, a)):
                    G.add_edge(u, v, 0, **dict(
                        segment_id=f"{u}-{v}-0", length=_hav(G.nodes[u]["y"], G.nodes[u]["x"],
                                                              G.nodes[v]["y"], G.nodes[v]["x"]),
                        free_flow_kph=float(DEFAULT_KPH[hw]), highway=hw,
                        coords=[[G.nodes[u]["y"], G.nodes[u]["x"]], [G.nodes[v]["y"], G.nodes[v]["x"]]],
                        flood_prone=(i == n // 2 and dj == 1 and j in (n // 2, n // 2 + 1)) or
                                    (j == n // 3 and di == 1 and i == 2),
                        name=""))
    return G


def _hav(lat1, lon1, lat2, lon2):
    """Haversine distance in metres; broadcasts over numpy arrays."""
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371000.0 * np.arcsin(np.sqrt(a))


def segment_index(G):
    return {d["segment_id"]: (u, v, k) for u, v, k, d in G.edges(keys=True, data=True)}


def nearest_node(G, lat, lon):
    ids = list(G.nodes)
    ys = np.array([G.nodes[i]["y"] for i in ids])
    xs = np.array([G.nodes[i]["x"] for i in ids])
    return ids[int(np.argmin(_hav(lat, lon, ys, xs)))]


def nearest_segment(G, lat, lon):
    """Nearest edge by distance to its coords vertices (approximate for long edges)."""
    best, best_d = None, float("inf")
    for *_, d in G.edges(keys=True, data=True):
        c = np.array(d["coords"])
        m = float(_hav(lat, lon, c[:, 0], c[:, 1]).min())
        if m < best_d:
            best, best_d = d["segment_id"], m
    return best
