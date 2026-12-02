import geopandas as gpd
import math

import numpy as np
import pytest
from shapely.geometry import LineString, MultiLineString

from policosm.geoNetworks import strokes as st


@pytest.fixture
def cross(make_edges):
    c = (0, 0)
    return make_edges([(1, 0, [(-10, 0), c]), (0, 2, [c, (10, 0)]), (3, 0, [(0, -10), c]), (0, 4, [c, (0, 10)])])


def test_interior_angle():
    assert st.interior_angle(np.array([1, 0]), np.array([-1, 0])) == pytest.approx(180)
    assert st.interior_angle(np.array([1, 0]), np.array([0, 2])) == pytest.approx(90)
    assert st.interior_angle(np.array([0, 0]), np.array([0, 2])) == 0.0


def test_cross(cross):
    coins = st.COINS(cross)
    strokes = coins.stroke_gdf()
    assert len(strokes) == 2 and strokes.index.name == "stroke_id"
    assert sorted(strokes.length) == [20.0, 20.0] and (strokes.n_segments == 2).all()
    attr = coins.stroke_attribute()
    assert attr.iloc[0] == attr.iloc[1] and attr.iloc[2] == attr.iloc[3] and attr.iloc[0] != attr.iloc[2]
    assert strokes.crs == cross.crs
    g = st.coins_to_nx(coins)
    assert g.number_of_edges() == 1
    data = next(iter(g.edges(data=True)))[2]
    assert data["number_connections"] == 1 and data["angles"] == [pytest.approx(90)]
    metrics = st.stroke_metrics(coins)
    assert (metrics.stroke_connectivity == 1).all() and (metrics.stroke_access == 0).all()
    assert metrics.stroke_orthogonality.tolist() == [pytest.approx(1), pytest.approx(1)]
    assert (metrics.stroke_spacing == 20).all()


def test_grid_strokes(grid_edges):
    # with threshold 0 boundary strokes turn at corners (mutual best continuation)
    assert len(st.COINS(grid_edges).stroke_gdf()) == 5
    coins = st.COINS(grid_edges, angle_threshold=100)
    strokes = coins.stroke_gdf()
    assert len(strokes) == 8 and (strokes.length == 300).all() and (strokes.n_segments == 3).all()
    g = st.coins_to_nx(coins)
    assert g.number_of_edges() == 16  # complete bipartite K4,4
    assert (st.stroke_connectivity(g) == 4).all()
    # every merged line is simple and straight
    assert all(line.is_simple for line in strokes.geometry)


def test_threshold_and_flow_mode(make_edges):
    ell = make_edges([(1, 2, [(0, 0), (10, 0)]), (2, 3, [(10, 0), (10, 10)])])
    assert len(st.COINS(ell).stroke_gdf()) == 1
    assert len(st.COINS(ell, angle_threshold=100).stroke_gdf()) == 2
    assert len(st.COINS(ell, angle_threshold=100, flow_mode=True).stroke_gdf()) == 1


def test_t_junction_and_ring(make_edges):
    t = make_edges([(1, 0, [(-10, 0), (0, 0)]), (0, 2, [(0, 0), (10, 0)]), (0, 3, [(0, 0), (0, 10)])])
    coins = st.COINS(t)
    attr = coins.stroke_attribute()
    assert attr.iloc[0] == attr.iloc[1] != attr.iloc[2]
    g = st.coins_to_nx(coins)
    assert st.stroke_access(g).tolist() == [0.0, 0.0]
    ring = make_edges([(1, 2, [(0, 0), (10, 0)]), (2, 3, [(10, 0), (10, 10)]),
                       (3, 4, [(10, 10), (0, 10)]), (4, 1, [(0, 10), (0, 0)])])
    strokes = st.COINS(ring).stroke_gdf()
    assert len(strokes) == 1 and strokes.length.iloc[0] == 40 and strokes.n_segments.iloc[0] == 4


def test_multi_vertex_edge_and_longest_segment_rule(make_edges):
    straight = make_edges([(1, 2, [(0, 0), (5, 0), (5, 0), (10, 0)])])
    assert st.COINS(straight).stroke_gdf().n_segments.tolist() == [2]
    zigzag = make_edges([(1, 2, [(0, 0), (10, 0), (10, 2)]), (2, 3, [(10, 2), (10, 30)])])
    coins = st.COINS(zigzag, angle_threshold=100)
    attr = coins.stroke_attribute()
    # the first edge is split by the sharp turn; its longest segment (10 m) defines its stroke
    seg_stroke = dict(zip(range(3), coins.segment_stroke))
    assert attr.iloc[0] == seg_stroke[0]


def test_repeated_connections_access(make_edges):
    # two strokes meeting twice: a straight line and an arc crossing it at both ends
    edges = make_edges([
        (1, 2, [(-10, 0), (0, 0)]), (2, 3, [(0, 0), (10, 0)]), (3, 4, [(10, 0), (20, 0)]),
        (2, 3, [(0, 0), (3, 4), (7, 4), (10, 0)], {"highway": "x"}),
    ])
    coins = st.COINS(edges, angle_threshold=100)
    strokes = coins.stroke_gdf()
    assert len(strokes) == 2
    g = st.coins_to_nx(coins)
    data = next(iter(g.edges(data=True)))[2]
    assert data["number_connections"] == 2
    assert st.stroke_access(g).tolist() == [1.0, 1.0]
    assert st.stroke_connectivity(g).tolist() == [2.0, 2.0]


def test_isolated_stroke_guards(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (10, 0)]), (3, 4, [(50, 50), (60, 50)])])
    g = st.coins_to_nx(st.COINS(edges))
    assert st.stroke_orthogonality(g).tolist() == [0.0, 0.0]
    assert all(math.isnan(v) for v in st.stroke_spacing(g))


def test_errors_and_empty(cross):
    with pytest.raises(TypeError):
        st.COINS(cross.drop(columns="geometry"))
    multi = gpd.GeoDataFrame(geometry=[MultiLineString([[(0, 0), (1, 0)], [(2, 0), (3, 0)]])])
    with pytest.raises(ValueError):
        st.COINS(multi)
    with pytest.raises(ValueError):
        st.COINS(cross, angle_threshold=180)
    empty = st.COINS(cross.iloc[0:0])
    assert len(empty.stroke_gdf()) == 0 and len(empty.stroke_attribute()) == 0
    assert st.coins_to_nx(empty).number_of_nodes() == 0
