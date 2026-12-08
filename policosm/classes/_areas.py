"""Shared machinery of the osmium handlers producing polygon GeoDataFrames."""

from __future__ import annotations

import logging
import re

import geopandas as gpd
import osmium
import pandas as pd
import shapely

from policosm.utils.osm_files import apply_with_areas
from policosm.utils.projections import get_most_accurate_epsg

logger = logging.getLogger(__name__)

_wkb_factory = osmium.geom.WKBFactory()
_NUMBER_RE = re.compile(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)')


def first_number(value) -> float | None:
    """First number found in a tag value (``'3;4'`` -> 3.0, ``'2,5'`` -> 2.5), None if there is none."""
    if value is None:
        return None
    match = _NUMBER_RE.search(str(value).replace(',', '.'))
    return float(match.group(0)) if match else None


def area_geometry(area) -> shapely.MultiPolygon | None:
    """Shapely MultiPolygon of an osmium area, None when it cannot be assembled."""
    try:
        return shapely.from_wkb(_wkb_factory.create_multipolygon(area))
    except (RuntimeError, osmium.InvalidLocationError, shapely.errors.GEOSException) as error:
        logger.debug('cannot build area %s: %s', area.orig_id(), error)
        return None


def project(gdf: gpd.GeoDataFrame, project_to_meters: bool, epsg: int | None) -> gpd.GeoDataFrame:
    """Project *gdf* (EPSG:4326) to *epsg* or to the most accurate metric CRS of its centre."""
    if epsg is not None:
        return gdf.to_crs(epsg)
    if project_to_meters and len(gdf):
        minx, miny, maxx, maxy = gdf.total_bounds
        return gdf.to_crs(get_most_accurate_epsg(((minx + maxx) / 2.0, (miny + maxy) / 2.0)))
    return gdf


class AreaHandler(osmium.SimpleHandler):
    """Base handler: collects ``self.records`` and builds a GeoDataFrame from them."""

    columns: list[str] = []

    def __init__(self):
        super().__init__()
        self.records: list[tuple] = []

    def reset(self) -> None:
        """Forget every collected record."""
        self.records = []

    def apply_file(self, filename, locations: bool = True, idx: str = 'flex_mem'):
        """
        Parse *filename*, retrying on a sorted copy when the file is not sorted.

        Node locations are always resolved (areas cannot be built without
        them); *locations* and *idx* are accepted for API compatibility.
        """
        return apply_with_areas(super(), filename, reset=self.reset)

    def to_geodataframe(self, crs=4326, project_to_meters: bool = False, epsg: int | None = None) -> gpd.GeoDataFrame:
        """
        GeoDataFrame of the collected features.

        Parameters
        ----------
        crs : CRS of the collected coordinates (OSM: 4326).
        project_to_meters : bool
            Project to the most accurate metric CRS of the extract.
        epsg : int, optional
            Explicit target CRS (overrides *project_to_meters*).
        """
        df = pd.DataFrame.from_records(self.records, columns=self.columns + ['geometry'])
        gdf = gpd.GeoDataFrame(df, geometry='geometry', crs=crs)
        return project(gdf, project_to_meters, epsg)
