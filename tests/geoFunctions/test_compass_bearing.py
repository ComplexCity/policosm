import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString

from policosm.geoFunctions.compass_bearing import (
    average_compass_bearing_line,
    circular_mean,
    circular_variance,
    compass_bearing,
    compass_bearings,
    edge_bearings,
    line_bearing,
)


@pytest.mark.parametrize("v, expected", [((0, 1), 0.0), ((1, 1), 45.0), ((1, 0), 90.0), ((0, -1), 180.0),
                                          ((-1, -1), 225.0), ((-1, 0), 270.0), ((-1, 1), 315.0)])
def test_compass_bearing_cardinal_directions(v, expected):
    assert compass_bearing((0, 0), v) == pytest.approx(expected)


def test_compass_bearing_degenerate_is_nan():
    assert np.isnan(compass_bearing((2, 3), (2, 3)))


def test_compass_bearings_vectorised():
    b = compass_bearings([0, 0, 5], [0, 0, 5], [0, 3, 5], [1, 0, 5])
    np.testing.assert_allclose(b[:2], [0.0, 90.0])
    assert np.isnan(b[2])


def test_circular_mean_wraps_around_north():
    angles = np.radians([350.0, 10.0])
    assert np.degrees(circular_mean(angles)) == pytest.approx(0.0, abs=1e-9)
    weighted = np.degrees(circular_mean(np.radians([0.0, 90.0]), weights=[1.0, 3.0]))
    assert weighted == pytest.approx(np.degrees(np.arctan2(3, 1)))
    with pytest.raises(ValueError):
        circular_mean(np.radians([0.0, 90.0]), weights=[1.0, 2.0, 3.0])


def test_circular_variance():
    assert circular_variance(np.radians([10.0, 10.0, 10.0])) == pytest.approx(0.0, abs=1e-12)
    assert circular_variance(np.radians([0.0, 180.0])) == pytest.approx(1.0)


def test_average_compass_bearing_line_legacy_cases():
    assert average_compass_bearing_line(LineString([(0, 0), (0, 1)])) == 0.0
    assert average_compass_bearing_line(LineString([(0, 0), (1, 1)])) == 45.0
    assert average_compass_bearing_line(LineString([(0, 0), (-1, -1)])) == 225.0
    zigzag = LineString([(0, 0), (1, 0), (2, 0), (2, 1), (1, 1), (0, 1), (0, 2)])
    assert average_compass_bearing_line(zigzag) == 0.0


def test_average_compass_bearing_line_is_length_weighted():
    # 3 m east then 1 m north: atan2 weighting of unit vectors (3*E + 1*N)
    line = LineString([(0, 0), (3, 0), (3, 1)])
    expected = (90 - np.degrees(np.arctan2(1, 3))) % 360
    assert average_compass_bearing_line(line) == pytest.approx(expected)


def test_average_compass_bearing_line_skips_repeated_vertices_and_zero_length():
    assert average_compass_bearing_line(LineString([(0, 0), (0, 0), (0, 5)])) == 0.0
    assert np.isnan(average_compass_bearing_line(LineString([(1, 1), (1, 1)])))


def test_line_bearing():
    assert line_bearing(LineString([(0, 0), (5, 5), (10, 0)])) == pytest.approx(90.0)


def test_edge_bearings(grid_edges):
    endpoints = edge_bearings(grid_edges)
    assert set(np.round(endpoints).astype(int)) == {0, 90}
    np.testing.assert_allclose(edge_bearings(grid_edges.geometry, method="average"), endpoints)
    with pytest.raises(ValueError):
        edge_bearings(grid_edges, method="median")
    series = gpd.GeoSeries([LineString([(0, 0), (0, -2)])])
    assert edge_bearings(series)[0] == pytest.approx(180.0)
