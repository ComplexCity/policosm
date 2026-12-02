import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import MultiPolygon, Point, Polygon, box

from policosm.geoFunctions.geodesic import ELLIPSOIDS, geodesic_buffer, geodesic_distance
from policosm.geoFunctions.random_points import random_points_in_polygon


def test_geodesic_buffer_radius_is_exact():
    lon, lat = 121.47, 31.23  # Shanghai
    circle = geodesic_buffer(lon, lat, 100_000, n_points=72, ellipsoid="CGCS2000")
    assert len(circle.exterior.coords) == 73
    xs, ys = circle.exterior.xy
    d = geodesic_distance(np.full(len(xs), lon), np.full(len(xs), lat), np.array(xs), np.array(ys))
    np.testing.assert_allclose(d, 100_000, rtol=1e-9)
    assert circle.contains(Point(lon, lat))


def test_geodesic_buffer_area_close_to_projected_circle():
    circle = gpd.GeoSeries([geodesic_buffer(2.35, 48.85, 1000)], crs=4326).to_crs(2154)
    assert circle.area.iloc[0] == pytest.approx(np.pi * 1000 ** 2, rel=1e-3)


@pytest.mark.parametrize("kwargs", [dict(distance=0), dict(n_points=2), dict(ellipsoid="mars"),
                                    dict(lon=200.0), dict(lat=95.0)])
def test_geodesic_buffer_invalid_arguments(kwargs):
    args = dict(lon=0.0, lat=0.0, distance=10.0)
    args.update(kwargs)
    with pytest.raises(ValueError):
        geodesic_buffer(**args)


def test_geodesic_buffer_antimeridian_and_pole():
    with pytest.raises(ValueError):
        geodesic_buffer(179.99, 0.0, 10_000)
    with pytest.raises(ValueError):
        geodesic_buffer(0.0, 89.99, 50_000)


def test_geodesic_distance_one_degree_equator():
    assert geodesic_distance(0, 0, 1, 0) == pytest.approx(111_319.49, rel=1e-6)
    assert set(ELLIPSOIDS) >= {"WGS84", "GRS80", "CGCS2000"}


def test_random_points_in_polygon_reproducible_and_inside():
    poly = Polygon([(0, 0), (10, 0), (0, 10)])
    a = random_points_in_polygon(poly, 200, seed=1)
    b = random_points_in_polygon(poly, 200, seed=1)
    assert len(a) == 200 and all(poly.contains(p) for p in a)
    assert [p.coords[0] for p in a] == [p.coords[0] for p in b]
    assert random_points_in_polygon(poly, 0) == []


def test_random_points_in_multipolygon_cover_both_parts():
    multi = MultiPolygon([box(0, 0, 1, 1), box(100, 100, 101, 101)])
    pts = random_points_in_polygon(multi, 100, seed=3)
    assert any(p.x < 50 for p in pts) and any(p.x > 50 for p in pts)


def test_random_points_invalid():
    with pytest.raises(ValueError):
        random_points_in_polygon(Polygon(), 3)
    with pytest.raises(ValueError):
        random_points_in_polygon(box(0, 0, 1, 1), -1)
    with pytest.raises(ValueError):
        random_points_in_polygon(Polygon([(0, 0), (1, 1), (2, 2)]), 3)
