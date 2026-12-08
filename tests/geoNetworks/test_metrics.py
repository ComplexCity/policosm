import math

import networkx as nx
import numpy as np
import pandas as pd
import pytest

from policosm.geoNetworks import metrics as m
from policosm.geoNetworks.convert import gdf_to_nx


@pytest.fixture
def path_edges(make_edges):
    # a(0,0) - b(100,0) - c(200,0)
    return make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (200, 0)])])


def test_as_graph_and_simple_graph(grid_edges, make_edges):
    g = m.as_graph(grid_edges)
    assert isinstance(g, nx.MultiGraph)
    assert m.as_graph(g) is g
    with pytest.raises(ValueError):
        m.as_graph(grid_edges.to_crs(4326))
    parallel = make_edges([(1, 2, [(0, 0), (0, 30), (10, 30), (10, 0)]), (1, 2, [(0, 0), (10, 0)])])
    s = m.simple_graph(m.as_graph(parallel))
    assert isinstance(s, nx.Graph) and not s.is_multigraph()
    assert s[1][2]["length"] == 10.0
    s2 = m.simple_graph(m.as_graph(parallel), weight=None)
    assert s2.number_of_edges() == 1
    assert m.simple_graph(s) is s
    directed = m.simple_graph(m.as_graph(parallel, directed=True))
    assert isinstance(directed, nx.DiGraph)


def test_global_indices_on_grid(grid_edges):
    assert m.meshedness(grid_edges) == pytest.approx(9 / 27)
    assert m.gamma(grid_edges) == pytest.approx(24 / 42)
    assert m.cyclomatic(grid_edges) == 9
    assert m.edge_node_ratio(grid_edges) == 1.5
    assert m.mean_node_degree(grid_edges) == 3.0
    assert m.proportion(grid_edges) == {1: 0.0, 3: 0.5, 4: 0.25}
    assert m.cds_length(grid_edges) == 0.0
    assert math.isnan(m.cds_length(grid_edges, mode="mean"))
    dens, weighted = m.node_density(grid_edges)
    assert dens == pytest.approx(16 / 2400) and weighted == pytest.approx(32 / 2400)


def test_indices_accept_graph(grid_edges):
    assert m.meshedness(gdf_to_nx(grid_edges)) == pytest.approx(1 / 3)


def test_guards_on_tiny_and_empty(path_edges, grid_edges):
    single = path_edges.iloc[:1]
    assert math.isnan(m.meshedness(single)) and math.isnan(m.gamma(single))
    empty = grid_edges.iloc[0:0]
    assert math.isnan(m.edge_node_ratio(empty))
    assert math.isnan(m.mean_node_degree(empty))
    assert math.isnan(m.proportion(empty)[3])
    assert m.cyclomatic(empty) == 0
    assert m.node_density(empty) == (0.0, 0.0)
    with pytest.raises(ValueError):
        m.proportion(path_edges, degrees=[])
    with pytest.raises(ValueError):
        m.cds_length(path_edges, mode="max")


def test_cyclomatic_disconnected(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (1, 0)]), (3, 4, [(5, 0), (6, 0)])])
    assert m.cyclomatic(edges) == 0  # e - v + p = 2 - 4 + 2
    assert m.cyclomatic(m.as_graph(edges, directed=True)) == 0


def test_path_specific_values(path_edges):
    assert m.cds_length(path_edges) == 200.0
    assert m.cds_length(path_edges, mode="mean") == 100.0
    assert m.proportion(path_edges, degrees=[1, 2]) == {1: pytest.approx(2 / 3), 2: pytest.approx(1 / 3)}
    deg = m.node_degree(path_edges)
    assert deg.to_dict() == {1: 1, 2: 2, 3: 1} and deg.name == "degree"


def test_self_loop_degree(make_edges):
    edges = make_edges([(1, 1, [(0, 0), (10, 0), (10, 10), (0, 0)]), (1, 2, [(0, 0), (-10, 0)])])
    assert m.node_degree(edges)[1] == 3


def test_mean_node_dist(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (100, 50)])])
    out = m.mean_node_dist(edges)
    assert out[2] == 75.0 and out[1] == 100.0
    g = m.as_graph(edges)
    g.add_node(99, x=0, y=0)
    assert math.isnan(m.mean_node_dist(g)[99])


def test_circuity(make_edges):
    edges = make_edges([
        (1, 2, [(0, 0), (0, 30), (40, 30)]),  # length 70, straight 50
        (2, 3, [(40, 30), (40, 0)]),
        (3, 3, [(40, 0), (50, 0), (50, 10), (40, 0)]),  # loop
    ])
    c = m.circuity(edges)
    assert c.iloc[0] == pytest.approx(1.4) and c.iloc[1] == 1.0 and math.isnan(c.iloc[2])
    loop_len = edges.geometry.iloc[2].length
    assert m.circuity_avg(edges) == pytest.approx((70 + 30 + loop_len) / 80)
    assert math.isnan(m.circuity_avg(edges.iloc[[2]]))


def test_orientation(grid_edges, make_edges):
    assert m.orientation_entropy(grid_edges) == pytest.approx(math.log(4))
    assert m.orientation_order(grid_edges) == pytest.approx(1.0)
    assert m.orientation_entropy(grid_edges, weight="length") == pytest.approx(math.log(4))
    # a single diagonal street: 2 directions
    diag = make_edges([(1, 2, [(0, 0), (10, 10)])])
    assert m.orientation_entropy(diag) == pytest.approx(math.log(2))
    # bins are centred on north: a bearing of 4 degrees falls into the 0 bin with 356
    near_north = make_edges([(1, 2, [(0, 0), (0.7, 10)]), (3, 4, [(0, 0), (-0.7, 10)])])
    assert m.orientation_entropy(near_north) == pytest.approx(math.log(2))
    assert math.isnan(m.orientation_entropy(grid_edges.iloc[0:0]))
    with pytest.raises(ValueError):
        m.orientation_entropy(grid_edges, num_bins=0)
    with pytest.raises(ValueError):
        m.orientation_order(grid_edges, num_bins=4)
    many = make_edges([(i, i + 100, [(0, 0), (math.sin(math.radians(a)), math.cos(math.radians(a)))])
                       for i, a in enumerate(range(0, 180, 10))])
    assert m.orientation_order(many) == pytest.approx(0.0, abs=1e-9)


def test_basic_stats_undirected(grid_edges):
    s = m.basic_stats(grid_edges, area=300 * 300)
    assert s["n"] == 16 and s["m"] == 24 and s["k_avg"] == 3.0
    assert s["edge_length_total"] == 2400 and s["edge_length_avg"] == 100
    assert s["streets_per_node_avg"] == 3.0
    assert s["streets_per_node_counts"] == {0: 0, 1: 0, 2: 4, 3: 8, 4: 4}
    assert s["streets_per_node_proportions"][3] == 0.5
    assert s["intersection_count"] == 16
    assert s["street_length_total"] == 2400 and s["street_segment_count"] == 24
    assert s["circuity_avg"] == pytest.approx(1.0)
    assert s["self_loop_proportion"] == 0
    assert s["node_density_km"] == pytest.approx(16 / 0.09)
    assert s["street_density_km"] == pytest.approx(2400 / 0.09)
    assert s["intersection_density_km"] == pytest.approx(16 / 0.09)
    assert s["edge_density_km"] == pytest.approx(2400 / 0.09)


def test_basic_stats_directed(directed_grid_edges, make_edges):
    s = m.basic_stats(directed_grid_edges, directed=True)
    assert s["m"] == 48 and s["street_segment_count"] == 24 and s["n"] == 16
    assert s["k_avg"] == 6.0 and s["streets_per_node_avg"] == 3.0
    # one-way arc without its reverse is still a street
    oneway = make_edges([(1, 2, [(0, 0), (10, 0)]), (2, 1, [(10, 0), (0, 0)]), (2, 3, [(10, 0), (20, 0)])])
    assert m.basic_stats(oneway, directed=True)["street_segment_count"] == 2


def test_basic_stats_errors_and_empty(grid_edges):
    with pytest.raises(ValueError):
        m.basic_stats(grid_edges, area=0)
    s = m.basic_stats(grid_edges.iloc[0:0])
    assert s["n"] == 0 and math.isnan(s["k_avg"]) and math.isnan(s["circuity_avg"])
    assert s["streets_per_node_counts"] == {0: 0}


def test_local_metrics_topological(grid_edges):
    out = m.local_metrics(grid_edges, radius=1)
    corner, inner = out.loc[1000], out.loc[1005]
    assert corner.meshedness == 0 and corner.gamma == pytest.approx(2 / 3)
    assert corner.cyclomatic == 0 and corner.edge_node_ratio == pytest.approx(2 / 3)
    assert corner.mean_node_degree == pytest.approx(8 / 3)
    assert corner.proportion_3 == pytest.approx(2 / 3) and corner.proportion_0 == 0
    assert corner.node_density == pytest.approx(3 / 200)
    assert corner.node_density_weighted == pytest.approx((1 + 2 + 2) / 200)
    assert inner.meshedness == 0 and inner.gamma == pytest.approx(4 / 9)
    out2 = m.local_metrics(grid_edges, radius=2, metrics=["meshedness", "cyclomatic"])
    assert list(out2.columns) == ["meshedness", "cyclomatic"]
    assert out2.loc[1000, "meshedness"] == pytest.approx(1 / 7) and out2.loc[1000, "cyclomatic"] == 1
    assert out2.index.name == "node_id" and len(out2) == 16


def test_local_metrics_metric_distance_equals_steps(grid_edges):
    a = m.local_metrics(grid_edges, radius=1)
    b = m.local_metrics(grid_edges, radius=100, distance="length")
    pd.testing.assert_frame_equal(a, b)


def test_local_metrics_dead_end_and_errors(make_edges, grid_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (200, 0)])])
    out = m.local_metrics(edges, radius=1, metrics=["cds_length", "proportion"])
    assert out.loc[2, "cds_length"] == 200 and out.loc[2, "proportion_0"] == pytest.approx(2 / 3)
    assert math.isnan(m.local_metrics(edges.iloc[:1], radius=1).loc[1, "meshedness"])
    with pytest.raises(ValueError):
        m.local_metrics(grid_edges, radius=-1)
    with pytest.raises(ValueError):
        m.local_metrics(grid_edges, radius=1, metrics=["foo"])
    directed = m.local_metrics(m.as_graph(grid_edges, directed=True), radius=1, metrics=["gamma"])
    assert directed.loc[1000, "gamma"] == pytest.approx(2 / 3)


def test_local_metrics_zero_length(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (0, 0)])])
    out = m.local_metrics(edges, radius=1, metrics=["node_density"])
    assert out.loc[1, "node_density"] == 0.0


def test_attach_to_nodes(grid_edges):
    deg = m.node_degree(grid_edges)
    nodes = m.attach_to_nodes(grid_edges, deg)
    assert nodes.loc[1005, "degree"] == 4 and nodes.crs == grid_edges.crs
    nodes2 = m.attach_to_nodes(grid_edges, {"deg": deg, "half": deg / 2}, nodes=nodes)
    assert nodes2.loc[1005, "half"] == 2 and "degree" in nodes2
    nodes3 = m.attach_to_nodes(grid_edges, pd.Series([1.0], index=[1000]))
    assert nodes3.loc[1000, "value"] == 1.0 and np.isnan(nodes3.loc[1001, "value"])
