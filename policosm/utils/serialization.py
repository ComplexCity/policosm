"""
Serialise and read back edge/node GeoDataFrames.

Created in March 2020 in UTSEUS, Shanghai University, @author: github.com/fpfaende
"""

from __future__ import annotations

import geopandas as gpd
import pandas as pd

__all__ = ['geodataframe_to_pickle', 'geodataframe_read_pickle', 'geodataframe_to_geoparquet',
           'geodataframe_read_geoparquet']


def geodataframe_to_pickle(gdf: gpd.GeoDataFrame, filename: str) -> None:
    """Pickle *gdf* to *filename*."""
    gdf.to_pickle(filename)


def geodataframe_read_pickle(filename: str, projection: int | str | None = None) -> gpd.GeoDataFrame:
    """
    Read a pickled (Geo)DataFrame with a ``geometry`` column.

    Parameters
    ----------
    projection : int or str, optional
        CRS to set when the pickle has none; an existing different CRS is
        overridden.
    """
    df = pd.read_pickle(filename)
    gdf = df if isinstance(df, gpd.GeoDataFrame) else gpd.GeoDataFrame(df, geometry='geometry')
    if projection is not None:
        gdf = gdf.set_crs(projection, allow_override=True)
    return gdf


def geodataframe_to_geoparquet(gdf: gpd.GeoDataFrame, filename: str) -> None:
    """Write *gdf* to a GeoParquet file (requires pyarrow). List columns such as ``path`` are kept."""
    gdf.to_parquet(filename)


def geodataframe_read_geoparquet(filename: str) -> gpd.GeoDataFrame:
    """Read a GeoParquet file written by :func:`geodataframe_to_geoparquet`."""
    return gpd.read_parquet(filename)
