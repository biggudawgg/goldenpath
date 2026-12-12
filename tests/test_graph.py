import networkx as nx

from goldenpath.graph import (build_graph, nearest_node, nearest_segment, segment_index,
                              synthetic_graph)

G = synthetic_graph()


def test_attrs():
    assert G.graph["source"] == "synthetic"
    for u, v, k, d in G.edges(keys=True, data=True):
        assert d["segment_id"] == f"{u}-{v}-{k}"
        assert isinstance(d["length"], float) and d["length"] > 0
        assert isinstance(d["free_flow_kph"], float) and d["free_flow_kph"] > 0
        assert isinstance(d["highway"], str)
        assert isinstance(d["coords"], list) and len(d["coords"][0]) == 2
        assert isinstance(d["flood_prone"], bool)
    assert any(d["flood_prone"] for *_, d in G.edges(data=True))
    assert len({d["highway"] for *_, d in G.edges(data=True)}) >= 3
    assert all("y" in d and "x" in d for _, d in G.nodes(data=True))


def test_deterministic_and_connected():
    assert segment_index(G) == segment_index(synthetic_graph())
    assert nx.is_strongly_connected(G)


def test_segment_ids_unique():
    assert len(segment_index(G)) == G.number_of_edges()


def test_nearest():
    n = 5
    d = G.nodes[n]
    assert nearest_node(G, d["y"] + 1e-5, d["x"] - 1e-5) == n
    u, v, k = segment_index(G)[nearest_segment(G, d["y"], d["x"])]
    assert n in (u, v)


def test_offline_fallback(tmp_path):
    assert build_graph(str(tmp_path / "none.graphml"), offline=True).graph["source"] == "synthetic"
