import math

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, Point, box

from policosm.geoNetworks.green_exposure import distance_to_green, green_polygons, street_green_ratio

CRS = "EPSG:2154"


def _street(width=10.0):
    return gpd.GeoDataFrame({"width": [width]}, geometry=[LineString([(0, 0), (100, 0)])], crs=CRS)


def test_ratio_half_band_green():
    # band: 15 m on each side beyond a 10 m carriageway, 100 m long -> 3000 m2; green fills the north band
    green = gpd.GeoDataFrame(geometry=[box(0, 5, 100, 20)], crs=CRS)
    ratio = street_green_ratio(_street(), green)
    assert ratio.iloc[0] == pytest.approx(0.5)


def test_ratio_counts_overlaps_once_and_ignores_carriageway():
    green = gpd.GeoDataFrame(geometry=[box(0, -20, 100, 20), box(10, 5, 50, 20)], crs=CRS)
    assert street_green_ratio(_street(), green).iloc[0] == pytest.approx(1.0)


def test_ratio_zero_without_green_and_default_width():
    edges = gpd.GeoDataFrame(geometry=[LineString([(0, 0), (50, 0)])], crs=CRS)
    green = gpd.GeoDataFrame(geometry=[box(500, 500, 600, 600)], crs=CRS)
    assert street_green_ratio(edges, green, width_column=None).iloc[0] == 0.0


def test_ratio_rejects_geographic_crs():
    edges = _street().to_crs(4326)
    with pytest.raises(ValueError):
        street_green_ratio(edges, gpd.GeoDataFrame(geometry=[box(0, 0, 1, 1)], crs=4326))


def test_green_polygons_points_lines_and_crown():
    green = gpd.GeoDataFrame({"diameter_crown": [np.nan, 8.0, np.nan]},
                             geometry=[Point(0, 0), Point(100, 0), LineString([(0, 50), (10, 50)])], crs=CRS)
    polys = green_polygons(green, point_radius=2.0, line_width=2.0)
    areas = sorted(polys.area)
    assert areas[0] == pytest.approx(math.pi * 4, rel=0.02)
    assert areas[1] == pytest.approx(20.0)
    assert areas[2] == pytest.approx(math.pi * 16, rel=0.02)


def test_distance_to_green_two_parks():
    green = gpd.GeoDataFrame(geometry=[box(0, 0, 10, 10), box(90, 0, 100, 10)], crs=CRS)
    extent = box(0, 0, 100, 10)
    regions = distance_to_green(green, extent=extent)
    assert len(regions) == 2
    assert regions.region_area.sum() == pytest.approx(1000.0)
    expected = math.sqrt(500 / math.pi) - math.sqrt(100 / math.pi)
    assert regions.green_distance.to_numpy() == pytest.approx([expected, expected])


def test_distance_to_green_per_zone_and_min_area():
    green = gpd.GeoDataFrame(geometry=[box(0, 0, 10, 10), box(90, 0, 100, 10), Point(50, 5)], crs=CRS)
    zones = gpd.GeoDataFrame({"name": ["west", "east"]}, geometry=[box(0, 0, 50, 10), box(50, 0, 100, 10)],
                             crs=CRS)
    out = distance_to_green(green, extent=box(0, 0, 100, 10), zones=zones, min_area=50)
    assert list(out.index) == [0, 1]
    assert out.iloc[0] == pytest.approx(out.iloc[1])
    with pytest.raises(ValueError):
        distance_to_green(green, min_area=1e9)
