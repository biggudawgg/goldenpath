"""End-to-end: Person 1 backend (mock) -> prediction/routing service -> the JSON the dashboard consumes.
Offline: synthetic graph, no network."""
import json
import os

os.environ["GP_OFFLINE"] = "1"

import pytest
from fastapi.testclient import TestClient

from goldenpath import service, sources
from mock_backend import app as mock


@pytest.fixture(scope="module")
def api():
    from goldenpath import graph
    real_build = graph.build_graph
    graph.build_graph = lambda **kw: graph.synthetic_graph()  # ignore any cached OSM graph: fast, deterministic
    with TestClient(service.app) as c:
        graph.build_graph = real_build
        yield c


def test_health_and_metrics(api):
    h = api.get("/v1/health").json()
    assert h["graph_source"] == "synthetic" and h["edges"] > 0 and h["data_source"] == "simulated"
    m = api.get("/v1/model/metrics").json()
    assert m["data_source"] == "simulated" and m["model"]["mae_kph"] >= 0


def test_heatmap_all_horizons(api):
    for hz in service.HORIZONS:
        r = api.get("/v1/heatmap", params={"horizon_min": hz}).json()
        assert r["segments"] and r["data_source"] == "simulated" and r["stale"] is False
        assert {s["level"] for s in r["segments"]} <= {"green", "yellow", "orange", "red", "grey"}
    known = api.get("/v1/heatmap", params={"hide_grey": "true"}).json()["segments"]
    assert all(s["level"] != "grey" for s in known)
    assert api.get("/v1/heatmap", params={"horizon_min": 7}).status_code == 422
    assert api.get("/v1/heatmap", params={"bbox": "a,b,c,d"}).status_code == 422


def _corners(api):
    nodes = service.S["G"].nodes(data=True)
    lats = sorted(d["y"] for _, d in nodes)
    lons = sorted(d["x"] for _, d in nodes)
    return [lats[0], lons[0]], [lats[-1], lons[-1]]


def test_route_and_reevaluate(api):
    o, d = _corners(api)
    r = api.post("/v1/route", json={"origin": o, "destination": d, "alternatives": 3}).json()
    best = r["best"]
    assert best["eta_s"] > 0 and best["distance_m"] > 0 and best["coords"] and best["reasons"]
    assert "destination_road" in r  # str, or None on unnamed roads (the synthetic grid has none)
    assert all(a["eta_s"] >= best["eta_s"] and a["extra_time_s"] >= 0 for a in r["alternatives"])
    assert r["time_saved_s"] >= 0
    again = api.get(f"/v1/route/{r['route_request_id']}").json()
    assert "changed" in again and again["best"]["eta_s"] > 0
    closer = api.get(f"/v1/route/{r['route_request_id']}", params={"from_lat": d[0], "from_lon": d[1]}).json()
    assert closer["best"]["eta_s"] < best["eta_s"]  # re-planned from the vehicle's new position, at the destination
    assert closer["changed"] is False  # moving along the route is not a route change
    assert service._same_road(["a", "b", "c"], ["x", "c"]) and not service._same_road(["a", "b", "c"], ["x", "d"])
    assert api.get(f"/v1/route/{r['route_request_id']}", params={"from_lat": d[0]}).status_code == 422
    assert api.get("/v1/route/nope").status_code == 404


def test_route_refuses_points_off_the_network(api, monkeypatch):
    o, d = _corners(api)
    far = api.post("/v1/route", json={"origin": [28.61, 77.21], "destination": d})  # Delhi
    assert far.status_code == 422 and "outside coverage" in far.json()["detail"]
    assert api.post("/v1/route", json={"origin": [123, 77.6], "destination": d}).status_code == 422
    rid = api.post("/v1/route", json={"origin": o, "destination": d}).json()["route_request_id"]
    assert api.get(f"/v1/route/{rid}", params={"from_lat": 0.0, "from_lon": 0.0}).status_code == 422
    assert rid in service.S["routes"]  # a bad re-check keeps the stored request


def test_route_store_is_bounded(api, monkeypatch):
    monkeypatch.setattr(service, "MAX_ROUTES", 2)
    o, d = _corners(api)
    ids = [api.post("/v1/route", json={"origin": o, "destination": d}).json()["route_request_id"] for _ in range(2)]
    api.get(f"/v1/route/{ids[0]}")  # used again: now the newest
    api.post("/v1/route", json={"origin": o, "destination": d})
    assert ids[0] in service.S["routes"] and ids[1] not in service.S["routes"] and len(service.S["routes"]) == 2


def test_hospitals_sorted_filtered_and_verified(api, monkeypatch, tmp_path):
    from goldenpath import hospitals
    G = service.S["G"]
    o, d = _corners(api)
    far = graph_node = max(G.nodes, key=lambda n: G.nodes[n]["y"] + G.nodes[n]["x"])
    near = min(G.nodes, key=lambda n: abs(G.nodes[n]["y"] - o[0]) + abs(G.nodes[n]["x"] - o[1]) + (n == graph_node))
    mk = lambda hid, n, **kw: {"id": hid, "name": hid, "lat": G.nodes[n]["y"], "lon": G.nodes[n]["x"], "address": None,
                               "phone": None, "website": None, "operator_type": None, "beds": None, "emergency": None,
                               "specialities": [], "entrance": None, "node": n, **kw}
    monkeypatch.setitem(service.S, "hospitals", [mk("far", far, emergency="yes"), mk("near", near)])
    vf = tmp_path / "v.json"
    monkeypatch.setattr(hospitals, "VERIFIED", str(vf))
    r = api.get("/v1/hospitals", params={"lat": o[0], "lon": o[1]}).json()
    assert [h["id"] for h in r["hospitals"]] == ["near", "far"] and r["hospitals"][0]["eta_s"] < r["hospitals"][1]["eta_s"]
    assert r["facilities"]["trauma"] == "Trauma unit" and r["data_source"]
    only = api.get("/v1/hospitals", params={"lat": o[0], "lon": o[1], "needs": "emergency"}).json()["hospitals"]
    assert [h["id"] for h in only] == ["far"] and only[0]["facilities"]["emergency"]["status"] == "unverified"
    assert api.get("/v1/hospitals", params={"lat": o[0], "lon": o[1], "needs": "helipad"}).status_code == 422
    assert api.get("/v1/hospitals", params={"lat": 28.6, "lon": 77.2}).status_code == 422  # outside coverage
    # a person verifies: picked up without a restart, and the entrance becomes the destination
    vf.write_text(json.dumps({"hospitals": {"near": {
        "facilities": {"emergency": {"available": True, "source": "called", "checked_on": "2026-12-13"}},
        "entrance": {"lat": d[0], "lon": d[1], "source": "visit", "checked_on": "2026-12-13"}}}}))
    h = api.get("/v1/hospitals/near", params={"lat": o[0], "lon": o[1]}).json()["hospital"]
    assert h["facilities"]["emergency"]["status"] == "verified" and h["destination"] == [d[0], d[1]]
    assert h["eta_s"] > r["hospitals"][0]["eta_s"]  # now routed to the far-corner entrance
    assert api.get("/v1/hospitals/nope").status_code == 404
    assert api.get("/v1/hospitals/near", params={"lat": o[0]}).status_code == 422


def test_route_registers_watch_with_backend(api, monkeypatch):
    sent = []
    monkeypatch.setattr(sources, "BACKEND", "http://mock")
    monkeypatch.setattr(sources, "watch_route", lambda rid, coords: sent.append((rid, coords)))
    o, d = _corners(api)
    r = api.post("/v1/route", json={"origin": o, "destination": d}).json()
    api.get(f"/v1/route/{r['route_request_id']}")  # re-check extends the watch
    assert [x[0] for x in sent] == [r["route_request_id"]] * 2 and sent[0][1] == r["best"]["coords"]
    monkeypatch.setattr(sources, "watch_route", lambda *a: 1 / 0)  # backend refusing must not break routing
    assert api.post("/v1/route", json={"origin": o, "destination": d}).status_code == 200


def test_short_backend_history_falls_back_to_simulated(monkeypatch):
    """A fresh Person 1 backend has minutes of history, not days: training must not crash."""
    import pandas as pd
    from goldenpath import graph
    G = graph.synthetic_graph()
    seg = next(iter(G.edges(data=True)))[2]["segment_id"]
    monkeypatch.setattr(graph, "build_graph", lambda **kw: G)
    monkeypatch.setattr(sources, "BACKEND", "http://mock")
    monkeypatch.setattr(sources, "fetch_observations", lambda since: pd.DataFrame(
        [{"segment_id": seg, "timestamp": sources.now(), "speed_kph": 20.0, "n_samples": 2}]))
    monkeypatch.setattr(sources, "fetch_weather", lambda: {"rain_mm_h": 0.0})
    service.load()
    assert service.S["metrics"]["data_source"] == "simulated"


def test_empty_live_feed_is_not_labelled_live(api, monkeypatch):
    monkeypatch.setattr(sources, "BACKEND", "http://mock")
    monkeypatch.setattr(sources, "fetch_observations", lambda since: service.sources_empty())
    monkeypatch.setattr(sources, "fetch_weather", lambda: {"rain_mm_h": 0.0})
    service.refresh()
    h = api.get("/v1/health").json()
    assert h["data_source"] == "historical"
    assert api.get("/v1/heatmap").json()["stale"] is True


def test_live_path_via_mock_backend(api, monkeypatch):
    """Person 1 feed -> refresh -> data_source 'live'."""
    mc = TestClient(mock.app)
    seg = next(iter(service.S["G"].edges(data=True)))[2]["segment_id"]
    monkeypatch.setattr(sources, "BACKEND", "http://mock")
    monkeypatch.setattr(sources, "_get", lambda path, **p: mc.get(path, params=p).json())
    # feed one fresh observation through the real fetch path
    # timestamp a little after refresh's `now`, like a real backend stamping at response time
    monkeypatch.setattr(sources, "fetch_observations", lambda since: __import__("pandas").DataFrame(
        [{"segment_id": seg, "timestamp": sources.now() + __import__("datetime").timedelta(seconds=2),
          "speed_kph": 5.0, "n_samples": 4}]))
    service.refresh()
    assert api.get("/v1/health").json()["data_source"] == "live"
    hm = api.get("/v1/heatmap").json()
    assert hm["stale"] is False
    assert next(s for s in hm["segments"] if s["segment_id"] == seg)["level"] != "grey"  # live obs actually used

