import math

import networkx as nx
import numpy as np
import pytest

from policosm.geoNetworks import centrality as c
from policosm.geoNetworks.convert import gdf_to_nx
from policosm.geoNetworks.metrics import simple_graph


@pytest.fixture
def path_edges(make_edges):
    # 1(0,0) - 2(100,0) - 3(200,0)
    return make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (200, 0)])])


@pytest.fixture
def square_edges(make_edges):
    pts = {1: (0, 0), 2: (100, 0), 3: (100, 100), 4: (0, 100)}
    return make_edges([(a, b, [pts[a], pts[b]]) for a, b in [(1, 2), (2, 3), (3, 4), (4, 1)]])


def test_closeness_path(path_edges):
    out = c.closeness(path_edges)
    assert out[2] == pytest.approx(2 / 200)
    assert out[1] == pytest.approx(2 / 300)
    steps = c.closeness(path_edges, weight=None)
    assert steps[2] == 1.0 and steps[1] == pytest.approx(2 / 3)


def test_closeness_matches_networkx(grid_edges):
    ours = c.closeness(grid_edges)
    ref = nx.closeness_centrality(simple_graph(gdf_to_nx(grid_edges)), distance="length")
    for node, value in ref.items():
        assert ours[node] == pytest.approx(value)


def test_local_closeness(path_edges, make_edges):
    out = c.closeness(path_edges, radius=100)
    # node 1 reaches only node 2: (1/100) * (1/2)
    assert out[1] == pytest.approx(1 / 100 * 1 / 2)
    assert out[2] == pytest.approx(2 / 200 * 2 / 2)
    lonely = gdf_to_nx(path_edges)
    lonely.add_node(9, x=0, y=0)
    assert c.closeness(lonely)[9] == 0.0


def test_closeness_directed_uses_outgoing(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (10, 0)])])
    out = c.closeness(edges, directed=True)
    assert out[1] == pytest.approx(1 / 10) and out[2] == 0.0


def test_betweenness(path_edges, grid_edges):
    nodes = c.betweenness(path_edges)
    assert nodes[2] == 1.0 and nodes[1] == 0.0
    raw = c.betweenness(path_edges, normalized=False)
    assert raw[2] == 1.0
    ref = nx.betweenness_centrality(simple_graph(gdf_to_nx(grid_edges)), weight="length")
    ours = c.betweenness(grid_edges)
    for node, value in ref.items():
        assert ours[node] == pytest.approx(value)
    sampled = c.betweenness(grid_edges, k=100, seed=1)
    assert len(sampled) == 16


def test_edge_betweenness_aligned(path_edges, make_edges):
    out = c.betweenness(path_edges, mode="edges", normalized=False)
    assert list(out.index) == list(path_edges.index)
    assert out.iloc[0] == 2.0 and out.iloc[1] == 2.0
    # reversed orientation and parallel edges share the value
    edges = make_edges([(1, 2, [(0, 0), (10, 0)]), (2, 1, [(10, 0), (0, 0)])])
    out2 = c.betweenness(edges, mode="edges", normalized=False)
    assert out2.iloc[0] == out2.iloc[1] == 1.0
    graph_out = c.betweenness(gdf_to_nx(path_edges), mode="edges")
    assert len(graph_out) == 2
    directed = c.betweenness(edges.iloc[:1], mode="edges", directed=True, normalized=False)
    assert directed.iloc[0] == 1.0


def test_betweenness_errors_and_local(path_edges, grid_edges):
    with pytest.raises(ValueError):
        c.betweenness(path_edges, mode="faces")
    with pytest.raises(ValueError):
        c.betweenness(path_edges, mode="edges", radius=10)
    local = c.betweenness(grid_edges, radius=100, normalized=False)
    # within 100 m an inner node is the centre of a 4-star: C(4,2) pairs
    assert local[1005] == 6.0 and local[1000] == 1.0


def test_straightness(square_edges, path_edges):
    out = c.straightness(square_edges)
    expected = (1 + 1 + math.sqrt(2) / 2) / 3
    for node in [1, 2, 3, 4]:
        assert out[node] == pytest.approx(expected)
    unnorm = c.straightness(square_edges, normalized=False)
    assert unnorm[1] == pytest.approx(expected)  # all reachable: same value
    assert c.straightness(path_edges)[1] == pytest.approx(1.0)
    local = c.straightness(square_edges, radius=100)
    assert local[1] == pytest.approx(1.0)
    g = gdf_to_nx(path_edges)
    g.add_node(9, x=1, y=1)
    out2 = c.straightness(g, normalized=False)
    assert out2[9] == 0.0 and out2[1] == pytest.approx(2 / 3)


def test_straightness_requires_positions():
    g = nx.Graph()
    g.add_edge("a", "b", length=1)
    with pytest.raises(ValueError):
        c.straightness(g)
    tuple_nodes = nx.Graph()
    tuple_nodes.add_edge((0, 0), (3, 4), length=5)
    assert c.straightness(tuple_nodes)[(0, 0)] == pytest.approx(1.0)


def test_reach_and_gravity(grid_edges):
    r = c.reach(grid_edges, radius=100)
    assert r[1000] == 2 and r[1005] == 4
    assert c.reach(grid_edges, radius=100, include_self=True)[1005] == 5
    weights = {1001: 10.0, 1004: 5.0}
    assert c.reach(grid_edges, radius=100, node_weights=weights)[1000] == 15.0
    g = gdf_to_nx(grid_edges)
    nx.set_node_attributes(g, 2.0, "pop")
    assert c.reach(g, radius=100, node_weights="pop")[1000] == 4.0
    assert c.gravity(grid_edges, radius=100, beta=0)[1005] == 4.0
    gv = c.gravity(grid_edges, radius=200, beta=0.01)
    assert gv[1000] == pytest.approx(2 * math.exp(-1) + 3 * math.exp(-2))
    for func in (c.reach, c.gravity):
        with pytest.raises(ValueError):
            func(grid_edges, radius=-1)
    with pytest.raises(ValueError):
        c.gravity(grid_edges, radius=10, beta=-1)


def test_pagerank(grid_edges, directed_grid_edges):
    pr = c.pagerank(directed_grid_edges)
    assert pr.sum() == pytest.approx(1.0)
    assert pr[1005] > pr[1000]
    pru = c.pagerank(grid_edges, directed=False, weight="length")
    assert pru.sum() == pytest.approx(1.0)


def test_information_and_efficiency(path_edges, make_edges):
    assert c.global_efficiency(path_edges) == pytest.approx(1.0)
    info = c.information_centrality(path_edges)
    assert info[2] == pytest.approx(1.0) and info[1] == pytest.approx(2 / 3)
    single = make_edges([(1, 1, [(0, 0), (1, 0), (0, 0)])])
    assert math.isnan(c.global_efficiency(single))
    assert math.isnan(c.information_centrality(single)[1])


def test_clustering(make_edges, grid_edges):
    tri = make_edges([(1, 2, [(0, 0), (1, 0)]), (2, 3, [(1, 0), (0, 1)]), (3, 1, [(0, 1), (0, 0)])])
    assert c.clustering(tri, kind="triangle").tolist() == [1.0, 1.0, 1.0]
    sq = c.clustering(grid_edges)
    ref = nx.square_clustering(nx.Graph(gdf_to_nx(grid_edges)))
    for node, value in ref.items():
        assert sq[node] == pytest.approx(value)
    assert sq.name == "square_clustering"
    with pytest.raises(ValueError):
        c.clustering(grid_edges, kind="cube")
    assert len(c.clustering(gdf_to_nx(grid_edges, directed=True))) == 16


def test_network_extent(path_edges, make_edges):
    ext = c.network_extent(path_edges)
    assert ext["diameter"] == 200 and ext["radius"] == 100
    assert ext["center"] == [2] and sorted(ext["periphery"]) == [1, 3]
    assert ext["eccentricity"][1] == 200 and ext["component_size"] == 3
    two = make_edges([(1, 2, [(0, 0), (1, 0)]), (2, 3, [(1, 0), (2, 0)]), (8, 9, [(9, 9), (9, 10)])])
    assert c.network_extent(two)["component_size"] == 3
    directed = make_edges([(1, 2, [(0, 0), (1, 0)]), (2, 1, [(1, 0), (0, 0)]), (2, 3, [(1, 0), (2, 0)])])
    assert c.network_extent(directed, directed=True)["component_size"] == 2
    with pytest.raises(ValueError):
        c.network_extent(path_edges.iloc[0:0])


def test_connectivity(grid_edges, path_edges, make_edges):
    conn = c.connectivity(grid_edges)
    assert conn["node_connectivity"] == 2 and conn["edge_connectivity"] == 2
    assert c.connectivity(path_edges)["node_connectivity"] == 1
    assert c.connectivity(gdf_to_nx(path_edges, directed=True))["edge_connectivity"] == 1
    single = make_edges([(1, 1, [(0, 0), (1, 0), (0, 0)])])
    assert c.connectivity(single) == {"node_connectivity": 0, "edge_connectivity": 0,
                                      "average_node_connectivity": 0.0}


def test_mca(path_edges, grid_edges):
    nodes = c.multiple_centrality_assessment(path_edges, information=True)
    assert {"closeness", "betweenness", "straightness", "information", "geometry"} <= set(nodes.columns)
    assert nodes.loc[2, "betweenness"] == 1.0
    local = c.multiple_centrality_assessment(grid_edges, radius=100)
    assert np.isfinite(local[["closeness", "betweenness", "straightness"]].to_numpy()).all()
    assert "information" not in local
