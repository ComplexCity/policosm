import numpy as np
import pytest
from shapely.geometry import LineString, Point

from policosm.geoNetworks import isochrone as iso
from policosm.geoNetworks.isochrone import IsochroneCalculator, covered_piece, isochrones
from policosm.geoNetworks.simplify_rdp import simplify_geometries


def test_reexported_geometry_helpers():
    assert callable(iso.cut_linestring) and callable(iso.asymmetric_line_buffer)
    assert callable(iso.asymmetric_segment_buffer)


def test_covered_piece():
    line = LineString([(0, 0), (100, 0)])
    assert covered_piece(line, 10, 50, 5) is None
    assert covered_piece(line, np.inf, 50, 5) is None
    full, t_end = covered_piece(line, 0, 50, 100)
    assert full.equals(line) and t_end == 50
    part, t_end = covered_piece(line, 10, 100, 60)
    assert part.length == pytest.approx(50.0) and t_end == 60
    free, t_end = covered_piece(line, 1, 0.0, 5)
    assert free.equals(line) and t_end == 1


@pytest.fixture
def calc(grid_edges):
    # 1 m/s everywhere so seconds == metres; buffer speed small to keep polygons thin
    return IsochroneCalculator(grid_edges, mode="foot", speed_m_s=1.0, walk_speed_m_s=1.0, directed=False,
                               buffer_speed_m_s=0.01)


def test_reachable_edges_from_mid_edge(calc):
    # origin 10 m south of the middle of edge 1000-1001 (x=50, y=0)
    reached = calc.reachable_edges(Point(50, -10), 165)
    times = {(u, v): (tu, tv) for u, v, tu, tv in zip(reached.u, reached.v, reached.time_u, reached.time_v)}
    assert times[(1000, 1001)] == (60.0, 60.0)  # 10 m walk + 50 m along
    assert times[(1000, 1004)][0] == 60.0 and times[(1000, 1004)][1] == 160.0
    assert (1004, 1008) in times  # reached at u only (160 < 165)
    assert (1008, 1012) not in times
    assert {"time_u", "time_v", "cost"} <= set(reached.columns)


def test_compute_covers_all_reachable_edges_not_only_tree(calc):
    polygon = calc.compute(Point(50, -10), 165)
    # 1004-1005 is reached from both ends (160 at 1004 and at 1005): not a tree edge for one of them
    assert polygon.contains(Point(103, 100)) or polygon.intersects(Point(103, 100).buffer(0.5))
    assert polygon.intersects(Point(100, 103))
    # the 5 s left at node 1004 cover 5 m towards 1008, not more
    assert polygon.intersects(Point(0, 104))
    assert not polygon.intersects(Point(0, 107))
    # access walk is covered
    assert polygon.intersects(Point(50, -9.5))


def test_compute_origin_edge_partially_covered(calc):
    # budget smaller than the trip to any vertex: only around the projection
    polygon = calc.compute(Point(50, -10), 30)
    assert polygon.intersects(Point(65, 0))
    assert not polygon.intersects(Point(75, 0.1).buffer(0.01))
    assert not polygon.is_empty


def test_compute_threshold_zero_and_walk_too_long(calc):
    assert calc.compute(Point(50, -10), 0).is_empty
    polygon = calc.compute(Point(50, -100), 50)  # 100 m walk > budget: only the access buffer
    assert polygon.area > 0
    assert not polygon.intersects(Point(50, 0))


def test_buffer_speed_defaults_to_walk_speed(grid_edges):
    car = IsochroneCalculator(grid_edges, mode="motorcar", directed=False)
    assert car.buffer_speed == car.walk_speed == 1.33
    polygon = car.compute(Point(150, 150), 60)
    # radius is at most 60 s * 1.33 m/s around reached roads, never kilometres
    minx, miny, maxx, maxy = polygon.bounds
    assert minx > -100 and maxx < 400


def test_compute_many_is_union_of_fastest(calc):
    a, b = Point(50, -10), Point(250, 310)
    both = calc.compute_many([a, b], 100)
    single_a = calc.compute(a, 100)
    single_b = calc.compute(b, 100)
    assert both.symmetric_difference(single_a.union(single_b)).area == pytest.approx(0, abs=1e-3)
    assert calc.compute_many([], 100).is_empty


def test_directed_one_way(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (200, 0)])])
    calc = IsochroneCalculator(edges, mode=None, speed_m_s=1.0, walk_speed_m_s=1.0, directed=True,
                               buffer_speed_m_s=0.01)
    reached = calc.reachable_edges(Point(50, 0), 1000)
    assert sorted(zip(reached.u, reached.time_u, reached.time_v)) == [(1, np.inf, 50.0), (2, 50.0, 150.0)]
    polygon = calc.compute(Point(50, 0), 1000)
    assert polygon.intersects(Point(190, 0))
    assert not polygon.intersects(Point(30, 0))  # cannot go backwards on a one-way street


def test_directed_two_way_goes_backward(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 1, [(100, 0), (0, 0)])])
    calc = IsochroneCalculator(edges, mode=None, speed_m_s=1.0, walk_speed_m_s=1.0, directed=True,
                               buffer_speed_m_s=0.01)
    assert calc.compute(Point(50, 0), 1000).intersects(Point(5, 0))


def test_custom_weight(grid_edges):
    edges = grid_edges.copy()
    edges["time_alt"] = 0.0  # every edge is "safe": everything reachable with any budget
    calc = IsochroneCalculator(edges, mode="bicycle", weight="time_alt", directed=False, buffer_speed_m_s=0.01)
    reached = calc.reachable_edges(Point(1, 1), 1)
    assert len(reached) == 24 and reached.time_u.max() < 1
    with pytest.raises(KeyError):
        IsochroneCalculator(edges, weight="nope")


def test_calculator_errors(grid_edges):
    with pytest.raises(ValueError):
        IsochroneCalculator(grid_edges, mode="plane")
    with pytest.raises(ValueError):
        IsochroneCalculator(grid_edges, speed_m_s=-1)
    with pytest.raises(ValueError):
        IsochroneCalculator(grid_edges.to_crs(4326))


def test_isochrones_nested(grid_edges):
    table = isochrones(grid_edges, Point(150, 150), thresholds=[120, 60], speed_m_s=1.0, directed=False)
    assert list(table.threshold) == [60.0, 120.0]
    assert table.crs == grid_edges.crs
    small, large = table.geometry
    assert large.buffer(1e-6).contains(small)
    assert large.area > small.area
    with pytest.raises(ValueError):
        isochrones(grid_edges, Point(0, 0), thresholds=[])


# ------------------------------------------------------------------ simplify_rdp

def test_simplify_geometries(make_edges):
    wiggly = [(0, 0), (10, 0.5), (20, -0.5), (30, 0.2), (40, 0)]
    edges = make_edges([(1, 2, wiggly), (2, 3, [(40, 0), (40, 10), (40, 20)])])
    out = simplify_geometries(edges, tolerance=1.0)
    assert list(out.geometry.iloc[0].coords) == [(0, 0), (40, 0)]
    assert list(out.geometry.iloc[1].coords) == [(40, 0), (40, 20)]
    kept = simplify_geometries(edges, tolerance=0.1)
    assert len(kept.geometry.iloc[0].coords) == 5
    assert len(edges.geometry.iloc[0].coords) == 5  # input untouched
    with pytest.raises(ValueError):
        simplify_geometries(edges, -1)


def test_simplify_geometries_ring_keeps_end_points(make_edges):
    ring = [(0, 0), (1, 0.1), (0, 0.2), (0, 0)]
    edges = make_edges([(1, 1, ring)])
    out = simplify_geometries(edges, tolerance=10, preserve_topology=False)
    coords = list(out.geometry.iloc[0].coords)
    assert coords[0] == (0, 0) and coords[-1] == (0, 0) and len(coords) >= 2


def test_isochrone_is_not_a_disc_by_default(grid_edges):
    # walking 10 minutes from a corner of a small grid: the streets, not a 800 m disc around the origin
    from shapely.geometry import Point as _Point

    from policosm.geoNetworks.isochrone import IsochroneCalculator as _Calculator
    capped = _Calculator(grid_edges, mode=None, directed=False).compute(_Point(0, 0), 600)
    disc = _Calculator(grid_edges, mode=None, directed=False, max_buffer_m=None).compute(_Point(0, 0), 600)
    assert disc.area > 3.14 * 790 ** 2  # the uncapped buffer contains the straight-line disc
    assert capped.area < (300 + 2 * 50) ** 2  # the grid (300 m wide) plus at most 50 m around it
    with __import__("pytest").raises(ValueError):
        _Calculator(grid_edges, mode=None, max_buffer_m=-1)
