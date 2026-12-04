"""
One-call extractors for public transport and administrative boundaries.

Replaces the legacy ``transportationGraph(filename)``.
"""

from __future__ import annotations

import geopandas as gpd

from policosm.classes.boundaries import Boundaries
from policosm.classes.transportation import ROUTE_MODES, Transportation

__all__ = ["transit_network", "admin_boundaries"]


def transit_network(filename: str, modes=ROUTE_MODES, speeds: dict | None = None, project_to_meters: bool = True,
                    epsg: int | None = None) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame, gpd.GeoDataFrame | None]:
    """
    Extract public transport routes, stops and transit edges from an OSM file.

    Parameters
    ----------
    filename : str
        ``.osm``, ``.osm.pbf`` or ``.osm.bz2`` file.
    modes : sequence of str
        ``route=*`` values to keep.
    speeds : dict, optional
        Commercial speed (km/h) per mode.
    project_to_meters : bool
        Project to a metric CRS (needed for ``transit_edges``).
    epsg : int, optional
        Target EPSG code (automatic local projection by default).

    Returns
    -------
    routes, stops, transit_edges : GeoDataFrame
        See :class:`policosm.classes.transportation.Transportation`;
        ``transit_edges`` is ``None`` when *project_to_meters* is False.
    """
    transport = Transportation(modes=modes, speeds=speeds).apply_file(filename)
    transport.process(project_to_meters=project_to_meters, epsg=epsg)
    return transport.routes, transport.stops, transport.transit_edges


def admin_boundaries(filename: str, admin_levels=(8,), epsg: int | None = None) -> gpd.GeoDataFrame:
    """
    Extract ``boundary=administrative`` polygons from an OSM file.

    Parameters
    ----------
    filename : str
    admin_levels : iterable of int or None
        Levels to keep (default municipalities, ``8``); ``None`` for all.
    epsg : int, optional
        Reproject the result (EPSG:4326 by default).
    """
    handler = Boundaries(admin_levels=admin_levels)
    handler.apply_file(str(filename), locations=True)
    return handler.to_geodataframe(epsg=epsg)
