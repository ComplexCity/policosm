import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString

from policosm.utils.serialization import (
    geodataframe_read_geoparquet,
    geodataframe_read_pickle,
    geodataframe_to_geoparquet,
    geodataframe_to_pickle,
)


@pytest.fixture
def gdf():
    return gpd.GeoDataFrame({'u': [1, 2], 'path': [[1, 5, 2], [2, 3]]},
                            geometry=[LineString([(0, 0), (1, 0)]), LineString([(1, 0), (1, 1)])], crs=2154)


def test_pickle_round_trip(tmp_path, gdf):
    path = tmp_path / 'edges.pkl'
    geodataframe_to_pickle(gdf, path)
    back = geodataframe_read_pickle(path)
    assert back.crs == gdf.crs and back.equals(gdf)
    assert geodataframe_read_pickle(path, 3857).crs.to_epsg() == 3857


def test_pickle_plain_dataframe(tmp_path, gdf):
    path = tmp_path / 'plain.pkl'
    pd.DataFrame(gdf).to_pickle(path)
    back = geodataframe_read_pickle(path, 2154)
    assert isinstance(back, gpd.GeoDataFrame) and back.crs.to_epsg() == 2154


def test_geoparquet_round_trip(tmp_path, gdf):
    pytest.importorskip('pyarrow')
    path = tmp_path / 'edges.parquet'
    geodataframe_to_geoparquet(gdf, path)
    back = geodataframe_read_geoparquet(path)
    assert back.crs == gdf.crs
    assert list(back.path.iloc[0]) == [1, 5, 2]
    assert back.geometry.equals(gdf.geometry)
