"""
Choose a metric projection (EPSG code) for a location.

:func:`get_most_accurate_epsg` looks for the smallest national/state
projection area containing the point (table in
:mod:`policosm.data.countries_epsg`) and falls back to the WGS84 UTM zone.
"""

from __future__ import annotations

import io
from functools import lru_cache

import geopandas
import pandas
import shapely
from utm import latlon_to_zone_number

from policosm.data.countries_epsg import countries_epsg_csv

__all__ = ['get_most_accurate_epsg', 'get_utm_epsg', 'countries_epsg']


@lru_cache(maxsize=1)
def countries_epsg() -> geopandas.GeoDataFrame:
    """Return (and cache) the table of projection areas: ``name``, ``epsg``, ``area`` and geometry (EPSG:4326)."""
    df = pandas.read_csv(io.StringIO(countries_epsg_csv), index_col=0)
    gdf = geopandas.GeoDataFrame(df, geometry=geopandas.GeoSeries.from_wkt(df['geometry']), crs=4326)
    gdf['area'] = shapely.area(gdf.geometry.to_numpy())  # degrees², only used for ranking
    return gdf


def _check(coordinates) -> tuple[float, float]:
    lon, lat = (float(c) for c in coordinates)
    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        raise ValueError(f'coordinates must be (longitude, latitude) in degrees, got {coordinates!r}')
    return lon, lat


def get_most_accurate_epsg(coordinates) -> int:
    """
    EPSG code of the most accurate metric projection for a point.

    Parameters
    ----------
    coordinates : tuple of float
        ``(longitude, latitude)`` in degrees.

    Returns
    -------
    int
        EPSG code of the smallest known projection area containing the point,
        or of its WGS84 UTM zone.
    """
    lon, lat = _check(coordinates)
    gdf = countries_epsg()
    candidates = gdf.iloc[gdf.sindex.query(shapely.Point(lon, lat), predicate='intersects')]
    if len(candidates):
        return int(candidates.loc[candidates['area'].idxmin(), 'epsg'])
    return get_utm_epsg((lon, lat))


def get_utm_epsg(coordinates) -> int:
    """
    EPSG code of the WGS84 UTM zone containing ``(longitude, latitude)``.

    Northern hemisphere zones are 326xx, southern ones 327xx (zone zero padded:
    zone 3 north is 32603).
    """
    lon, lat = _check(coordinates)
    zone = latlon_to_zone_number(lat, lon)
    return (32600 if lat >= 0 else 32700) + zone
