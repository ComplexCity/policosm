import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point

from policosm.geoFunctions.nearest import ckdnearest, nearest, nearest_node

CRS = "EPSG:2154"


@pytest.fixture
def people():
    return gpd.GeoDataFrame({"name": ["John", "Smith", "Soap"]},
                            geometry=[Point(1, 1), Point(2, 2), Point(0, 2)], crs=CRS, index=[10, 11, 12])


@pytest.fixture
def places():
    return gpd.GeoDataFrame({"place": ["Work", "Shops", "Home"], "size": [1, 2, 3]},
                            geometry=[LineString([(100, 0), (100, 1)]),
                                      LineString([(101, 0), (101, 1), (102, 3)]),
                                      LineString([(-1, 0), (-1, 100)])], crs=CRS, index=["w", "s", "h"])


def test_nearest_exact_distance_to_lines(people, places):
    out = nearest(people, places, columns=["place", "size"])
    assert list(out.index) == [10, 11, 12]
    assert list(out.nearest_index) == ["h", "h", "h"]
    np.testing.assert_allclose(out.nearest_distance, [2.0, 3.0, 1.0])
    assert out["size"].dtype.kind in "if" and list(out.place) == ["Home"] * 3


def test_nearest_max_distance_leaves_nan(people, places):
    out = nearest(people, places, max_distance=1.5)
    assert out.loc[12, "nearest_index"] == "h"
    assert pd.isna(out.loc[10, "nearest_index"])
    assert np.isnan(out.loc[11, "nearest_distance"])


def test_nearest_errors_and_empty(people, places):
    with pytest.raises(ValueError):
        nearest(people, places.to_crs(4326))
    empty = nearest(people.iloc[0:0], places, columns=["place"])
    assert len(empty) == 0 and "place" in empty.columns


def test_ckdnearest_matches_vertices(people, places):
    out = ckdnearest(people, places, ["place"])
    # nearest vertex of 'h' is (-1, 0) for John (dist sqrt(5)) -> still Home
    assert list(out.place) == ["Home", "Home", "Home"]
    assert out.dist.iloc[0] == pytest.approx(np.sqrt(5))
    polygons = gpd.GeoDataFrame(geometry=[Point(100, 5).buffer(1)], crs=CRS)
    assert ckdnearest(polygons, places).nearest_index.iloc[0] == "s"  # (102, 3) is 2.83 m away, w is 4 m
    with pytest.raises(ValueError):
        ckdnearest(people.iloc[0:0], places)


def test_nearest_node(people):
    dist, node = nearest_node((0, 1.9), people)
    assert node == 12 and dist == pytest.approx(0.1)
    dist, node = nearest_node(Point(2.1, 2.0), people)
    assert node == 11
    with pytest.raises(ValueError):
        nearest_node((0, 0), people.iloc[0:0])
