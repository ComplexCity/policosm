"""One call extraction of building footprints from an OSM file."""

from __future__ import annotations

import os

import geopandas as gpd

from policosm.classes.buildings import Buildings

__all__ = ['buildings_polygons']


def buildings_polygons(filename: str | os.PathLike, project_to_meters: bool = False,
                       epsg: int | None = None) -> gpd.GeoDataFrame:
    """
    Building footprints of an OSM file.

    Parameters
    ----------
    filename : path
    project_to_meters : bool
        Project to the most accurate metric CRS of the extract.
    epsg : int, optional
        Target CRS (overrides *project_to_meters*).

    Returns
    -------
    GeoDataFrame
        See :class:`policosm.classes.buildings.Buildings` for the columns.
    """
    handler = Buildings()
    handler.apply_file(filename)
    return handler.to_geodataframe(project_to_meters=project_to_meters, epsg=epsg)
