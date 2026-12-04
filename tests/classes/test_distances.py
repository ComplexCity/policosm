import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from policosm.classes.distances import Distances, network_metric


def test_network_distance_points_and_nodes(grid_edges):
    d = Distances(grid_edges)
    assert d.network_distance(1000, 1015) == 600.0
    assert d.network_distance(Point(1, 2), Point(299, 301)) == 600.0
    assert d.network_distance((1, 2), (101, 0), include_snap=True) == pytest.approx(100 + np.hypot(1, 2) + 1)
    assert d.network_distance(np.int64(1005), 1005) == 0.0
    with pytest.raises(KeyError):
        d.network_distance(1, 1000)


def test_nearest_nodes(grid_edges):
    d = Distances(grid_edges)
    ids, dist = d.nearest_nodes([Point(110, 95), (310, 0)])
    assert ids.tolist() == [1005, 1003] and dist[1] == 10.0
    ids, dist = d.nearest_nodes([])
    assert len(ids) == 0 and len(dist) == 0


def test_distance_matrix(grid_edges):
    d = Distances(grid_edges)
    pts = gpd.GeoSeries([Point(0, 0), Point(300, 300), Point(100, 0)], index=["a", "b", "c"])
    m = d.distance_matrix(pts)
    assert list(m.index) == ["a", "b", "c"] and list(m.columns) == ["a", "b", "c"]
    assert m.loc["a", "b"] == 600 and m.loc["a", "c"] == 100 and m.loc["b", "b"] == 0
    cut = d.distance_matrix([1000], [1001, 1015], cutoff=150)
    assert cut.iloc[0, 0] == 100 and np.isinf(cut.iloc[0, 1])
    assert list(cut.index) == [0] and list(cut.columns) == [0, 1]
    snap = d.distance_matrix([(0, 5)], [(100, 5)], include_snap=True, cutoff=109)
    assert np.isinf(snap.iloc[0, 0])
    snap2 = d.distance_matrix([(0, 5)], [(100, 5)], include_snap=True)
    assert snap2.iloc[0, 0] == 110


def test_directed_and_weights(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (10, 0)]), (2, 3, [(10, 0), (20, 0)])], max_speed=5)
    d = Distances(edges, directed=True)
    assert d.network_distance(1, 3) == 20.0 and np.isinf(d.network_distance(3, 1))
    w = Distances(edges, weight="max_speed")
    assert w.network_distance(1, 3) == 10.0
    with pytest.raises(ValueError):
        Distances(edges.iloc[0:0])
    with pytest.raises(ValueError):
        Distances(edges.to_crs(4326))


def test_cache_is_bounded(grid_edges):
    d = Distances(grid_edges, cache_size=2)
    for node in [1000, 1001, 1002, 1000]:
        d.network_distance(node, 1015)
    assert len(d._cache) == 2


def test_metric_and_sklearn(make_edges, grid_edges):
    d = Distances(grid_edges)
    metric = d.metric()
    assert metric(np.array([0.0, 0.0]), np.array([300.0, 300.0])) == 600.0
    disconnected = make_edges([(1, 2, [(0, 0), (10, 0)]), (3, 4, [(100, 0), (110, 0)])])
    d2 = Distances(disconnected)
    assert network_metric([0, 0], [100, 0], distances=d2, unreachable=1e12) == 1e12
    assert np.isinf(network_metric([0, 0], [100, 0], distances=d2))
    sklearn = pytest.importorskip("sklearn.neighbors")
    X = np.array([[0.0, 0.0], [300.0, 0.0], [0.0, 100.0]])
    tree = sklearn.BallTree(X, metric=network_metric, distances=d)
    dist, idx = tree.query([[100.0, 0.0]], k=1)
    assert dist[0][0] == 100.0
