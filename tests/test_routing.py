import networkx as nx

from goldenpath.routing import find_routes, reference_route, travel_time_along


def _fx(flood_b=False):
    """A->B->D (short, 2x1000m) vs A->C->D (2x1200m), plus parallel slow edge A-B."""
    G = nx.MultiDiGraph()
    for n in "ABCD":
        G.add_node(n, y=12.9, x=77.5)

    def e(u, v, L, sid, flood=False, name=None):
        G.add_edge(u, v, key=0, segment_id=sid, length=L, free_flow_kph=40.0, highway="primary",
                   coords=[[12.9, 77.5], [12.9, 77.51]], flood_prone=flood, **({"name": name} if name else {}))
    e("A", "B", 1000, "AB", flood_b, "Low Rd"); e("B", "D", 1000, "BD")
    e("A", "C", 1200, "AC"); e("C", "D", 1200, "CD")
    G.add_edge("A", "B", key=1, segment_id="AB1", length=1000, free_flow_kph=10.0, highway="primary",
               coords=[[12.9, 77.5]], flood_prone=flood_b)
    return G


free = lambda s, m: 40.0


def test_best_is_short_and_extra_time():
    rs = find_routes(_fx(), "A", "D", free)
    assert rs[0]["segment_ids"] == ["AB", "BD"] and rs[0]["extra_time_s"] == 0
    assert rs[1]["segment_ids"] == ["AC", "CD"]
    assert abs(rs[1]["extra_time_s"] - (rs[1]["eta_s"] - rs[0]["eta_s"])) < 1e-9 and rs[1]["extra_time_s"] > 0
    assert all(1 <= len(r["reasons"]) <= 3 for r in rs)


def test_congestion_switches_route():
    slow = lambda s, m: 5.0 if s == "BD" else 40.0
    rs = find_routes(_fx(), "A", "D", slow)
    assert rs[0]["segment_ids"] == ["AC", "CD"]
    assert any("congested" in x for x in rs[0]["reasons"])


def test_level_crossing_delays_and_reroutes():
    G = _fx()
    G["A"]["B"][0].update(crossings=1, delay_s=45.0)
    rs = find_routes(G, "A", "D", free)
    assert rs[0]["segment_ids"] == ["AC", "CD"]  # 400 m longer (36 s) beats a 45 s expected wait
    assert rs[0]["level_crossings"] == 0 and rs[1]["level_crossings"] == 1
    eta_plain, _ = travel_time_along(_fx(), [("A", "B", 0), ("B", "D", 0)], free)
    eta_cross, _ = travel_time_along(G, [("A", "B", 0), ("B", "D", 0)], free)
    assert eta_cross == eta_plain + 45.0


def test_time_dependent():
    G = _fx()
    edges = [("A", "B", 0), ("B", "D", 0)]
    drop = lambda s, m: 40.0 if m < 1 else 10.0
    eta_dyn, per = travel_time_along(G, edges, drop)
    eta_static, _ = travel_time_along(G, edges, lambda s, m: 40.0)
    assert eta_dyn > eta_static and len(per) == 2


def test_flood():
    G = _fx(flood_b=True)
    rain = find_routes(G, "A", "D", free, rain_mm_h=7)
    assert rain[0]["segment_ids"] == ["AC", "CD"] and len(rain) == 1
    assert any("flood" in x for x in rain[0]["reasons"])
    dry = find_routes(G, "A", "D", free, rain_mm_h=0)
    assert dry[0]["segment_ids"] == ["AB", "BD"]


def test_flood_unavoidable_warns():
    G = _fx(flood_b=True)
    G.remove_edge("A", "C")
    rs = find_routes(G, "A", "D", free, rain_mm_h=7)
    assert rs and rs[0]["feasible"] and "WARNING" in rs[0]["reasons"][0]


def test_unreachable_and_reference():
    G = _fx(); G.add_node("Z", y=0, x=0)
    assert find_routes(G, "A", "Z", free) == []
    here = find_routes(G, "A", "A", free)
    assert len(here) == 1 and here[0]["eta_s"] == 0 and reference_route(G, "A", "A", free)["distance_m"] == 0
    assert reference_route(G, "A", "D", free)["segment_ids"] == ["AB", "BD"]
