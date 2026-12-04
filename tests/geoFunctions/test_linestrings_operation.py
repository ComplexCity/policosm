import pytest
from shapely.geometry import LineString, Point, Polygon

from policosm.geoFunctions.linestrings_operation import (
    asymmetric_line_buffer,
    asymmetric_segment_buffer,
    cut_linestring,
    join_linestrings,
    join_opposing_linestrings,
)

LINE0 = LineString([(0, 0), (1, 1)])
LINE1 = LineString([(1, 1), (2, 2)])
LINE2 = LineString([(2, 2), (3, 3)])


def test_join_linestrings():
    assert join_linestrings([]) is None
    assert join_linestrings([LINE0]) is LINE0
    assert join_linestrings([LINE0, LINE2]) is None
    assert join_linestrings([LINE0, LINE1]).equals(LineString([(0, 0), (1, 1), (2, 2)]))
    joined = join_linestrings([LINE0, LINE1, LINE2])
    assert list(joined.coords) == [(0, 0), (1, 1), (2, 2), (3, 3)]


def test_join_opposing_linestrings_reverses_as_needed():
    assert join_opposing_linestrings([]) is None
    assert join_opposing_linestrings([LINE0]) is LINE0
    reversed1 = LineString([(2, 2), (1, 1)])
    assert list(join_opposing_linestrings([LINE0, reversed1, LINE2]).coords) == [(0, 0), (1, 1), (2, 2), (3, 3)]
    # first line backwards
    first_backwards = LineString([(1, 1), (0, 0)])
    assert list(join_opposing_linestrings([first_backwards, LINE1]).coords) == [(0, 0), (1, 1), (2, 2)]
    assert join_opposing_linestrings([LINE0, LINE2]) is None


def test_cut_linestring():
    line = LineString([(0, 0), (10, 0), (10, 10)])
    assert cut_linestring(line, 0)[0].equals(line)
    assert len(cut_linestring(line, 20)) == 1
    before, after = cut_linestring(line, 15)
    assert list(before.coords) == [(0, 0), (10, 0), (10, 5)]
    assert list(after.coords) == [(10, 5), (10, 10)]
    before, after = cut_linestring(line, 10)  # exactly on a vertex
    assert list(before.coords) == [(0, 0), (10, 0)]
    assert list(after.coords) == [(10, 0), (10, 10)]
    assert before.length + after.length == pytest.approx(line.length)


def test_asymmetric_segment_buffer_shapes():
    a, b = Point(0, 0), Point(10, 0)
    capsule = asymmetric_segment_buffer(a, b, 2.0, 1.0)
    assert isinstance(capsule, Polygon)
    assert capsule.contains(Point(-1.9, 0)) and capsule.contains(Point(10.9, 0))
    assert not capsule.contains(Point(10, 1.5))
    assert capsule.bounds[1] == pytest.approx(-2.0, abs=0.05)
    cone = asymmetric_segment_buffer(a, b, 2.0, 0.0)
    assert cone.contains(Point(9, 0)) and cone.area < capsule.area
    assert asymmetric_segment_buffer(a, b, 0.0, 0.0).is_empty
    with pytest.raises(ValueError):
        asymmetric_segment_buffer(a, b, -1.0, 0.0)


def test_asymmetric_line_buffer_tapers():
    line = LineString([(0, 0), (50, 0), (100, 0)])
    poly = asymmetric_line_buffer(line, 10.0, 0.0)
    # at x=50 the radius is 5, at x=0 it is 10
    assert poly.contains(Point(0, 9.5)) and not poly.contains(Point(50, 6))
    assert poly.contains(Point(50, 4.5))
    assert asymmetric_line_buffer(line, 3.0, 3.0).equals(line.buffer(3.0))
    assert asymmetric_line_buffer(line, 0.0, 0.0).is_empty
    with pytest.raises(ValueError):
        asymmetric_line_buffer(line, -1.0, 2.0)


def test_asymmetric_line_buffer_degenerate_line_and_repeated_vertices():
    point_line = LineString([(5, 5), (5, 5)])
    assert asymmetric_line_buffer(point_line, 1.0, 2.0).area == pytest.approx(Point(5, 5).buffer(2.0).area)
    repeated = LineString([(0, 0), (0, 0), (10, 0)])
    assert asymmetric_line_buffer(repeated, 2.0, 1.0).contains(Point(5, 1.4))


def test_asymmetric_line_buffer_rounding_to_zero():
    # the radius interpolated at the last vertex rounds to -6e-14 here; it must be clipped, not rejected
    from shapely.geometry import LineString as _Line

    from policosm.geoFunctions.linestrings_operation import asymmetric_line_buffer as _buffer
    line = _Line([[3730675.53, 3288334.75], [3730709.15, 3288377.02], [3730756.09, 3288378.25],
                  [3730762.08, 3288396.33], [3730766.85, 3288426.34], [3730779.94, 3288439.63],
                  [3730794.43, 3288444.61]])
    polygon = _buffer(line, 364.298, 0.0)
    assert polygon.area > 0 and polygon.contains(line.interpolate(0.5, normalized=True))
