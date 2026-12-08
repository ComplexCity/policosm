"""
Administrative boundaries extraction from OpenStreetMap.

Replaces the legacy ``Transportation.draw_bounds`` which drew municipality
outlines as graph edges.  Boundaries are now (multi)polygons assembled by
osmium from closed ways and multipolygon/boundary relations.
"""

from __future__ import annotations

import logging

import geopandas as gpd
import osmium
import pandas as pd
import shapely.wkb

logger = logging.getLogger(__name__)

__all__ = ["Boundaries"]

_COLUMNS = ["osm_id", "osm_type", "name", "admin_level", "ref", "insee", "population", "geometry"]


def _to_int(value):
    try:
        return int(str(value).replace(" ", ""))
    except (TypeError, ValueError):
        return None


class Boundaries(osmium.SimpleHandler):
    """
    Collect ``boundary=administrative`` areas.

    Parameters
    ----------
    admin_levels : iterable of int or None
        Admin levels to keep (default ``(8,)``, municipalities in most
        countries).  ``None`` keeps every level.

    Examples
    --------
    >>> boundaries = Boundaries(admin_levels=(8,))
    >>> boundaries.apply_file("region.osm.pbf", locations=True)  # doctest: +SKIP
    >>> gdf = boundaries.to_geodataframe()  # doctest: +SKIP
    """

    def __init__(self, admin_levels=(8,)):
        super().__init__()
        self.admin_levels = None if admin_levels is None else {int(level) for level in admin_levels}
        self.records: list[tuple] = []
        self._wkb = osmium.geom.WKBFactory()

    def area(self, a):
        if a.tags.get("boundary") != "administrative":
            return
        level = _to_int(a.tags.get("admin_level"))
        if level is None or (self.admin_levels is not None and level not in self.admin_levels):
            return
        try:
            geometry = shapely.wkb.loads(self._wkb.create_multipolygon(a), hex=True)
        except RuntimeError as error:  # broken or incomplete rings
            logger.warning("boundary %s skipped: %s", a.orig_id(), error)
            return
        self.records.append((
            a.orig_id(),
            "way" if a.from_way() else "relation",
            a.tags.get("name"),
            level,
            a.tags.get("ref"),
            a.tags.get("ref:INSEE"),
            _to_int(a.tags.get("population")),
            geometry,
        ))

    def to_geodataframe(self, epsg: int | None = None) -> gpd.GeoDataFrame:
        """
        Return the boundaries as a GeoDataFrame (EPSG:4326 unless *epsg*).

        Columns: ``osm_id``, ``osm_type`` (``way``/``relation``), ``name``,
        ``admin_level``, ``ref``, ``insee`` (``ref:INSEE``), ``population``
        and the MultiPolygon ``geometry``.
        """
        gdf = gpd.GeoDataFrame(pd.DataFrame(self.records, columns=_COLUMNS), geometry="geometry", crs=4326)
        if epsg is not None:
            gdf = gdf.to_crs(epsg=epsg)
        return gdf
