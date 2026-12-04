"""
Buildings: an osmium handler extracting building footprints.

Columns of :meth:`Buildings.to_geodataframe`: ``osm_id`` (way or relation
id), ``osm_type`` (``'way'``/``'relation'``), ``building`` (tag value),
``amenity``, ``height`` (metres, NaN if unknown), ``levels`` (NaN if
unknown) and the MultiPolygon ``geometry``.

Created in February 2017 in ComplexCity Lab, @author: github.com/fpfaende
"""

from __future__ import annotations

import math

import geopandas as gpd

from policosm.classes._areas import AreaHandler, area_geometry, first_number
from policosm.utils.tags import get_width_from_tag

__all__ = ['Buildings', 'parse_height']


def parse_height(value) -> float:
    """Height in metres from a ``height`` tag (``'12'``, ``'12,5 m'``, ``'40 ft'``), NaN when invalid."""
    height = get_width_from_tag(value)
    return float(height) if height is not None else math.nan


class Buildings(AreaHandler):
    """
    Osmium handler collecting buildings (closed ways and multipolygon relations tagged ``building``).

    Examples
    --------
    >>> buildings = Buildings()
    >>> buildings.apply_file('city.osm.pbf')
    >>> gdf = buildings.to_geodataframe(project_to_meters=True)
    """

    columns = ['osm_id', 'osm_type', 'building', 'amenity', 'height', 'levels']

    @property
    def buildings(self) -> list[tuple]:
        """Collected records (backward compatible name)."""
        return self.records

    def area(self, a) -> None:
        building = a.tags.get('building')
        if building is None or building == 'no':
            return
        geometry = area_geometry(a)
        if geometry is None:
            return
        levels = first_number(a.tags.get('building:levels'))
        self.records.append((a.orig_id(), 'way' if a.from_way() else 'relation', building,
                             a.tags.get('amenity'), parse_height(a.tags.get('height')),
                             levels if levels is not None and levels >= 0 else math.nan, geometry))

    def getPolygons(self) -> gpd.GeoDataFrame:
        """Deprecated alias of :meth:`to_geodataframe` (EPSG:4326)."""
        return self.to_geodataframe()
