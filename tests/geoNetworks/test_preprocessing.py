import math

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString

from policosm.geoNetworks import preprocessing as pp


def test_stable_node_id():
    a = pp.stable_node_id("cluster", 1, 2)
    assert a == pp.stable_node_id("cluster", 1, 2) and a < 0
    assert a != pp.stable_node_id("cluster", 2, 1)


def test_add_topology(make_edges):
    lines = gpd.GeoDataFrame(geometry=[LineString([(0, 0), (1, 0)]), LineString([(1, 0), (2, 0)])], crs=2154)
    topo = pp.add_topology(lines)
    assert topo.v.iloc[0] == topo.u.iloc[1] and topo.u.iloc[0] != topo.v.iloc[1]
    assert "u" not in lines.columns
    edges = make_edges([(1, 2, [(0, 0), (1, 0)])])
    assert pp.add_topology(edges) is edges
    with pytest.raises(TypeError):
        pp.add_topology([LineString([(0, 0), (1, 0)])])


def test_remove_false_nodes(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (10, 0)]), (2, 3, [(10, 0), (20, 0)], {"highway": "primary"}),
                        (3, 4, [(20, 0), (30, 5)])])
    out = pp.remove_false_nodes(edges)
    assert len(out) == 1 and out.length.iloc[0] == pytest.approx(20 + math.hypot(10, 5))
    kept = pp.remove_false_nodes(edges, merge_on=["highway"])
    assert len(kept) == 3
    lines = gpd.GeoDataFrame(geometry=list(edges.geometry), crs=2154)
    assert len(pp.remove_false_nodes(lines)) == 1


def test_close_gaps(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (10, 0)]), (3, 4, [(10.5, 0), (20, 0)]),
                        (5, 6, [(30, 0), (30.4, 0)])], length=0.0)
    out = pp.close_gaps(edges, tolerance=1.0)
    assert len(out) == 2  # the 0.4 m edge collapses
    assert out.v.iloc[0] == out.u.iloc[1] < 0
    assert out.geometry.iloc[0].coords[-1] == (10.25, 0.0) == out.geometry.iloc[1].coords[0]
    assert out["length"].iloc[0] == pytest.approx(10.25)
    assert len(pp.close_gaps(edges, tolerance=0.1)) == 3
    lines = gpd.GeoDataFrame(geometry=[LineString([(0, 0), (10, 0)]), LineString([(10.2, 0), (20, 0)])], crs=2154)
    closed = pp.close_gaps(lines, tolerance=0.5)
    assert closed.v.iloc[0] == closed.u.iloc[1]
    with pytest.raises(ValueError):
        pp.close_gaps(edges, tolerance=0)
    assert len(pp.close_gaps(edges.iloc[0:0], tolerance=1)) == 0


@pytest.fixture
def junction(make_edges):
    # 10 m square of nodes 1..4 with four 100 m arms
    sq = {1: (0, 0), 2: (10, 0), 3: (10, 10), 4: (0, 10)}
    segments = [(a, b, [sq[a], sq[b]]) for a, b in [(1, 2), (2, 3), (3, 4), (4, 1)]]
    segments += [(21, 22, [(500, 500), (600, 500)])]  # unrelated street
    segments += [(1, 11, [(0, 0), (-100, 0)]), (2, 12, [(10, 0), (110, 0)]),
                 (3, 13, [(10, 10), (110, 10)]), (14, 4, [(-100, 10), (0, 10)])]
    return make_edges(segments, length=0.0)


def test_consolidate_methods(junction):
    centre = (5.0, 5.0)
    out = pp.consolidate_intersections(junction, tolerance=15, rebuild_edges_method="euclidean")
    assert len(out) == 5
    assert out.loc[4, "u"] == 21 and out.loc[4, "geometry"].length == 100
    out = out.drop(index=4)
    cid = out.u.iloc[0]
    assert cid < 0 and (out[["u", "v"]] == cid).any(axis=1).all()
    assert out.geometry.iloc[0].coords[0] == centre
    assert out.length.iloc[0] == pytest.approx(math.hypot(105, 5))
    assert out["length"].iloc[0] == pytest.approx(math.hypot(105, 5))
    ext = pp.consolidate_intersections(junction, tolerance=15, rebuild_edges_method="extend")
    assert ext.loc[5].geometry.length == pytest.approx(100 + math.hypot(5, 5))
    # the last arm ends at the cluster: centre appended at the end
    assert ext.loc[8].geometry.coords[-1] == centre and ext.loc[8, "v"] == cid
    spi = pp.consolidate_intersections(junction, tolerance=15)
    x = 5 - math.sqrt(22.5 ** 2 - 25)
    assert spi.loc[5].geometry.coords[1] == pytest.approx((x, 0), abs=0.05)  # polygonal circle
    assert spi.loc[5].geometry.length == pytest.approx(22.5 + (100 + x), abs=0.05)


def test_consolidate_self_loops_and_noop(make_edges, junction):
    edges = make_edges([(1, 2, [(0, 0), (5, 0)]), (1, 2, [(0, 0), (0, 30), (5, 30), (5, 0)]),
                        (2, 3, [(5, 0), (200, 0)])])
    spider = pp.consolidate_intersections(edges, tolerance=10)
    assert len(spider) == 2 and (spider.u.iloc[0] == spider.v.iloc[0])
    eucl = pp.consolidate_intersections(edges, tolerance=10, rebuild_edges_method="euclidean")
    assert len(eucl) == 1
    # an arm entirely inside the spider radius becomes a straight segment
    arm = make_edges([(1, 2, [(0, 0), (5, 0)]), (2, 3, [(5, 0), (12, 0)])])
    out = pp.consolidate_intersections(arm, tolerance=6)
    assert np.allclose(out.geometry.iloc[0].coords[:], [(2.5, 0.0), (11.5, 0.0), (12.0, 0.0)], atol=0.05)
    short_arm = make_edges([(1, 2, [(0, 0), (5, 0)]), (2, 3, [(5, 0), (5, 6)])])
    out = pp.consolidate_intersections(short_arm, tolerance=5.5)
    assert out.geometry.iloc[0].coords[:] == [(2.5, 0.0), (5.0, 6.0)]
    # an arm whose far end is also clustered and fully inside both circles
    both = make_edges([(1, 2, [(0, 0), (1, 0)]), (2, 3, [(1, 0), (3, 0)]), (3, 4, [(3, 0), (4, 0)])])
    out = pp.consolidate_intersections(both, tolerance=1.5)
    assert out.geometry.iloc[0].coords[:] == [(0.5, 0.0), (3.5, 0.0)]
    far = pp.consolidate_intersections(junction, tolerance=1)
    assert len(far) == len(junction)
    assert len(pp.consolidate_intersections(junction.iloc[0:0])) == 0
    with pytest.raises(ValueError):
        pp.consolidate_intersections(junction, rebuild_edges_method="magic")
    with pytest.raises(ValueError):
        pp.consolidate_intersections(junction, tolerance=-1)


def test_spider_two_clustered_ends(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (2, 0)]), (2, 3, [(2, 0), (100, 0)]),
                        (3, 4, [(100, 0), (102, 0)])])
    out = pp.consolidate_intersections(edges, tolerance=3)
    assert len(out) == 1
    coords = out.geometry.iloc[0].coords
    assert coords[0] == (1.0, 0.0) and coords[-1] == (101.0, 0.0)
    assert out.geometry.iloc[0].length == pytest.approx(100)


@pytest.fixture
def tee(make_edges):
    return make_edges([(1, 2, [(0, 0), (100, 0)]), (3, 4, [(50, 5), (50, 50)]),
                       (5, 6, [(100, 5), (100, 60)]), (7, 8, [(5, 5), (5, 5)])])


def test_extend_lines_network(tee):
    out = pp.extend_lines(tee, tolerance=10)
    assert "source_edge" in out.columns and out.index.name == "edge_id"
    vertical = out[out.source_edge == 1].iloc[0]
    assert vertical.geometry.coords[0] == (50.0, 0.0) and vertical.u < 0
    pieces = out[out.source_edge == 0]
    assert len(pieces) == 2 and pieces.length.sum() == pytest.approx(100)
    assert vertical.u in set(pieces.u) | set(pieces.v)
    at_end = out[out.source_edge == 2].iloc[0]
    assert at_end.u == 2 and at_end.geometry.coords[0] == (100.0, 0.0)  # hit an existing node
    assert len(out) == 5
    unchanged = pp.extend_lines(tee, tolerance=2)
    assert unchanged.geometry.iloc[1].coords[0] == (50.0, 5.0)


def test_extend_lines_end_side_and_existing_start(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (1, 3, [(0, 0), (0, 50)]),
                        (4, 5, [(30, 40), (30, 5)]), (6, 7, [(-40, 0), (-5, 0)])])
    out = pp.extend_lines(edges, tolerance=10)
    down = out[out.source_edge == 2].iloc[0]
    assert down.geometry.coords[-1] == (30.0, 0.0) and down.v < 0
    west = out[out.source_edge == 3].iloc[0]
    assert west.v == 1 and west.geometry.coords[-1] == (0.0, 0.0)


def test_extend_lines_target_and_barrier(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (55, 0)])])
    boundary = gpd.GeoDataFrame(geometry=[LineString([(60, -10), (60, 10)])], crs=2154)
    out = pp.extend_lines(edges, tolerance=10, target=boundary, extension=2)
    assert out.geometry.iloc[0].coords[-1] == (62.0, 0.0) and out.v.iloc[0] == 2
    wall = gpd.GeoDataFrame(geometry=[LineString([(57, -10), (57, 10)])], crs=2154)
    blocked = pp.extend_lines(edges, tolerance=10, target=boundary, barrier=wall)
    assert blocked.geometry.iloc[0].coords[-1] == (55.0, 0.0)
    with pytest.raises(ValueError):
        pp.extend_lines(edges, tolerance=0)
    with pytest.raises(ValueError):
        pp.extend_lines(edges, tolerance=1, extension=-1)
    assert len(pp.extend_lines(edges.iloc[0:0], tolerance=1)) == 0


@pytest.fixture
def roundabout(make_edges):
    ring = {i: (10 * math.cos(math.radians(45 * i)), 10 * math.sin(math.radians(45 * i))) for i in range(8)}
    segments = [(i, (i + 1) % 8, [ring[i], ring[(i + 1) % 8]], {"highway": "roundabout"}) for i in range(8)]
    for i in (0, 2, 4, 6):
        x, y = ring[i]
        segments.append((i, 100 + i, [ring[i], (x * 10, y * 10)]))
    # a large square block far away
    sq = [(1000, 0), (1100, 0), (1100, 100), (1000, 100)]
    segments += [(200 + k, 200 + (k + 1) % 4, [sq[k], sq[(k + 1) % 4]]) for k in range(4)]
    return make_edges(segments, length=0.0)


def test_roundabout_simplification(roundabout):
    out = pp.roundabout_simplification(roundabout)
    arms = out[out.simplification_group == 0]
    assert len(out) == 8 and len(arms) == 4
    centre = arms.u.iloc[0]
    assert centre < 0 and (arms.u == centre).all()
    assert arms.geometry.iloc[0].coords[0] == pytest.approx((0.0, 0.0))
    assert arms["length"].iloc[0] == pytest.approx(100.0)
    assert (out[out.simplification_group == -1].u >= 200).all()
    assert len(pp.roundabout_simplification(roundabout, max_area=100)) == len(roundabout)


def test_roundabout_reversed_arm_and_noop(make_edges, roundabout):
    flipped = roundabout.copy()
    row = flipped.index[8]
    flipped.loc[row, ["u", "v"]] = [flipped.loc[row, "v"], flipped.loc[row, "u"]]
    flipped.loc[row, "geometry"] = flipped.loc[row, "geometry"].reverse()
    out = pp.roundabout_simplification(flipped)
    arm = out.loc[row]
    assert arm.v < 0 and arm.geometry.coords[-1] == pytest.approx((0.0, 0.0))
    path = make_edges([(1, 2, [(0, 0), (1, 0)])])
    assert (pp.roundabout_simplification(path).simplification_group == -1).all()
    assert len(pp.roundabout_simplification(path.iloc[0:0])) == 0
    square = make_edges([(1, 2, [(0, 0), (10, 0)]), (2, 3, [(10, 0), (10, 10)]),
                         (3, 4, [(10, 10), (0, 10)]), (4, 1, [(0, 10), (0, 0)])])
    assert len(pp.roundabout_simplification(square, circom_threshold=0.9)) == 4
    with pytest.raises(ValueError):
        pp.roundabout_simplification(path, circom_threshold=0)
    with pytest.raises(ValueError):
        pp.roundabout_simplification(path, area_threshold=1.5)
