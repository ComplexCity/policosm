import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point

from policosm.geoNetworks.add_nodes import add_nodes, new_node_ids
from policosm.geoNetworks.clean import component_labels
from policosm.geoNetworks.snap_to_network import NetworkSnapper, as_points


# ------------------------------------------------------------------ snapper

@pytest.fixture
def long_edge(make_edges):
    # a 1 km straight edge whose vertices are far from the test point, and a short one near a vertex
    return make_edges([
        (1, 2, [(0, 0), (1000, 0)]),
        (3, 4, [(1200, 300), (1210, 300)], {"foot": False}),
    ])


def test_as_points():
    assert len(as_points(Point(0, 0))) == 1
    assert len(as_points([Point(0, 0), Point(1, 1)])) == 2
    gdf = gpd.GeoDataFrame(geometry=[Point(0, 0)], index=["a"])
    assert list(as_points(gdf).index) == ["a"]
    with pytest.raises(TypeError):
        as_points([LineString([(0, 0), (1, 1)])])


def test_snap_uses_arc_length_and_finds_long_edges(long_edge):
    snapper = NetworkSnapper(long_edge, mode="foot", speed_m_s=2.0, walk_speed_m_s=1.0)
    vertex, offset, edge, projected = snapper.snap(Point(300, 40))
    assert edge == 0 and vertex == 1
    assert projected.equals(Point(300, 0))
    assert offset == pytest.approx(40 / 1.0 + 300 / 2.0)
    u, tu, v, tv, edge, _ = snapper.snap_both_vertices(Point(300, 40))
    assert (u, v) == (1, 2)
    assert tu == pytest.approx(40 + 150) and tv == pytest.approx(40 + 350)


def test_snap_arc_length_on_curved_edge(make_edges):
    # U shaped edge: straight-line distance to v is short but the arc is long
    edges = make_edges([(1, 2, [(0, 0), (0, 100), (10, 100), (10, 0)])])
    snapper = NetworkSnapper(edges, mode=None, speed_m_s=1.0, walk_speed_m_s=1.0)
    row = snapper.snap_many([Point(-1, 10)]).iloc[0]
    assert row.along == pytest.approx(10.0)
    assert row.v_time == pytest.approx(1 + 200)  # 210 m arc minus 10 m
    assert row.vertex == 1


def test_snap_mode_filter_and_many(long_edge):
    foot = NetworkSnapper(long_edge, mode="foot")
    # closer to the non-walkable edge, must still snap to the walkable one
    assert foot.snap(Point(1205, 290))[2] == 0
    every = NetworkSnapper(long_edge, mode=None)
    assert every.snap(Point(1205, 290))[2] == 1
    table = every.snap_many(gpd.GeoSeries([Point(10, 5), Point(1205, 290)], index=["a", "b"]))
    assert list(table.index) == ["a", "b"] and list(table.edge) == [0, 1]
    assert list(every.nearest_edges([Point(990, 1)])) == [0]
    assert every.snap_many([]).empty


def test_snapper_errors(long_edge):
    with pytest.raises(ValueError):
        NetworkSnapper(long_edge, mode="plane")
    with pytest.raises(KeyError):
        NetworkSnapper(long_edge.drop(columns="bicycle"), mode="bicycle")
    with pytest.raises(ValueError):
        NetworkSnapper(long_edge.assign(motorcar=False), mode="motorcar")
    with pytest.raises(ValueError):
        NetworkSnapper(long_edge, walk_speed_m_s=0)


def test_snapper_duplicate_index(long_edge):
    edges = long_edge.copy()
    edges.index = [0, 0]
    snapper = NetworkSnapper(edges, mode=None)
    assert snapper.snap(Point(1205, 290))[2] == 1


# ------------------------------------------------------------------ add_nodes

def test_new_node_ids(make_edges):
    edges = make_edges([(1, -3, [(0, 0), (1, 0)]), ("a", 2, [(1, 0), (2, 0)])])
    assert new_node_ids(edges, 3) == [-4, -5, -6]


def test_add_nodes_splits_edge_and_links_points(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (100, 100)])])
    points = gpd.GeoSeries([Point(30, 10), Point(60, -5), Point(-20, 3), Point(100, 50)], index=list("abcd"))
    out, mapping = add_nodes(edges, points)

    assert list(mapping.index) == list("abcd")
    # a, b split edge 0 at x=30 and x=60; c projects beyond u -> reuses node 1; d splits edge 1
    assert mapping.loc["c", "projection_node"] == 1
    assert mapping.loc["a", "edge"] == 0 and mapping.loc["d", "edge"] == 1
    np.testing.assert_allclose(mapping.distance.to_numpy(dtype=float), [10, 5, np.hypot(20, 3), 0])
    # d lies on the edge: its node is the projection node, no connector
    assert mapping.loc["d", "node_id"] == mapping.loc["d", "projection_node"]

    assert 0 not in out.index and 1 not in out.index
    assert out.length.sum() == pytest.approx(200 + 10 + 5 + np.hypot(20, 3))
    pieces = out[out.osm_id.str.startswith("0-s")]
    assert sorted(pieces.length.round(6)) == [30.0, 30.0, 40.0]
    assert (pieces.highway == "residential").all()
    connectors = out[out.osm_id.str.startswith("access-")]
    assert len(connectors) == 3 and (connectors.highway == "path").all()
    assert (connectors.layer == "virtual").all() and (pieces.layer == "road").all()
    assert component_labels(out).max() == 0
    # ids are negative, unique and deterministic
    new_ids = set(out.u[out.u < 0]) | set(out.v[out.v < 0])
    assert len(new_ids) == 6  # 3 projection nodes + 3 off-network points (d is on the edge)
    again, _ = add_nodes(edges, points)
    assert set(again.u[again.u < 0]) | set(again.v[again.v < 0]) == new_ids
    # every piece geometry is oriented from u to v
    positions = {}
    for u, v, g in zip(out.u, out.v, out.geometry):
        positions.setdefault(u, g.coords[0])
        positions.setdefault(v, g.coords[-1])
        assert positions[u] == g.coords[0] and positions[v] == g.coords[-1]


def test_add_nodes_same_projection_and_vertex(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)])])
    points = [Point(50, 10), Point(50, -10), Point(100, 20)]
    out, mapping = add_nodes(edges, points, point_ids=["p1", "p2", "p3"], connector_attributes={"highway": "access"})
    assert mapping.projection_node.iloc[0] == mapping.projection_node.iloc[1]
    assert mapping.projection_node.iloc[2] == 2
    assert list(mapping.node_id) == ["p1", "p2", "p3"]
    assert len(out) == 2 + 3
    assert set(out[out.osm_id.str.startswith("access")].highway) == {"access"}


def test_add_nodes_directed_two_way_street(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 1, [(100, 0), (0, 0)]),
                        (2, 3, [(100, 0), (200, 0)])], one_way=False)
    edges.loc[2, "one_way"] = True
    points = [Point(25, 5), Point(75, 5), Point(150, 5)]
    out, mapping = add_nodes(edges, points, directed=True)
    # two-way street split twice in both directions, one-way edge split once
    assert set(out.osm_id[out.osm_id.str.contains("-s")]) == {"0-s0", "0-s1", "0-s2", "1-s0", "1-s1", "1-s2",
                                                              "2-s0", "2-s1"}
    reverse = out[out.osm_id.str.startswith("1-s")]
    assert all(g.coords[0][0] > g.coords[-1][0] for g in reverse.geometry)
    assert len(out[out.osm_id.str.startswith("access")]) == 6  # both directions
    p0 = mapping.projection_node.iloc[0]
    assert ((out.u == p0) & (out.osm_id.str.startswith("1-s"))).any()


def test_add_nodes_points_snapped_on_reverse_arc(make_edges):
    # the reverse arc comes first: points snapped on it are moved to its twin consistently
    edges = make_edges([(2, 1, [(100, 0), (0, 0)]), (1, 2, [(0, 0), (100, 0)])])
    out, mapping = add_nodes(edges, [Point(30, 5)], directed=True)
    assert len(out[out.osm_id.str.contains("-s")]) == 4
    assert out.length.sum() == pytest.approx(200 + 10)


def test_add_nodes_snapped_on_second_arc_is_moved_to_first(make_edges):
    # the first arc is not walkable, so the snapper picks the second one: positions are mirrored
    edges = make_edges([(1, 2, [(0, 0), (100, 0)], {"foot": False}), (2, 1, [(100, 0), (0, 0)])])
    out, mapping = add_nodes(edges, [Point(30, 5)], directed=True, mode="foot")
    assert mapping.edge.iloc[0] == 0
    first = out[out.osm_id.str.startswith("0-s")].sort_values("osm_id")
    assert list(first.length.round(6)) == [30.0, 70.0]
    second = out[out.osm_id.str.startswith("1-s")].sort_values("osm_id")
    assert list(second.length.round(6)) == [70.0, 30.0]


def test_add_nodes_max_distance_mode_and_empty(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (3, 4, [(0, 50), (100, 50)], {"foot": False})])
    out, mapping = add_nodes(edges, [Point(50, 45), Point(50, 500)], max_distance=100, mode="foot")
    assert mapping.edge.iloc[0] == 0
    assert pd.isna(mapping.node_id.iloc[1])
    empty_out, empty_map = add_nodes(edges, [])
    assert len(empty_out) == 2 and empty_map.empty


def test_add_nodes_errors(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)])])
    with pytest.raises(ValueError):
        add_nodes(edges, [Point(1, 1)], point_ids=[1, 2])
    with pytest.raises(TypeError):
        add_nodes(edges, [Point(1, 1)], colour="red")
    with pytest.raises(ValueError):
        add_nodes(edges.to_crs(4326), [Point(1, 1)])


def test_add_nodes_keeps_path_and_length_columns(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)])])
    edges["path"] = [[1, 2]]
    edges["length"] = [100.0]
    out, mapping = add_nodes(edges, [Point(40, 3)])
    assert sorted(out.length.round(6)) == sorted(out["length"].round(6))
    assert all(len(p) == 2 for p in out.path)
