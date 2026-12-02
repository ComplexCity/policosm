"""One call extraction of green spaces from an OSM file."""

from __future__ import annotations

import os

import geopandas as gpd

from policosm.classes.green_spaces import GreenSpaces

__all__ = ['green_spaces']


def green_spaces(filename: str | os.PathLike, points_and_lines: bool = True, project_to_meters: bool = False,
                 epsg: int | None = None) -> gpd.GeoDataFrame:
    """
    Parks, woods, grass and other vegetation of an OSM file.

    Parameters
    ----------
    filename : path
    points_and_lines : bool
        Also return isolated trees, tree rows and hedges.
    project_to_meters : bool
        Project to the most accurate metric CRS of the extract.
    epsg : int, optional
        Target CRS (overrides *project_to_meters*).

    Returns
    -------
    GeoDataFrame
        See :class:`policosm.classes.green_spaces.GreenSpaces` for the columns.
    """
    handler = GreenSpaces(points_and_lines=points_and_lines)
    handler.apply_file(filename)
    return handler.to_geodataframe(project_to_meters=project_to_meters, epsg=epsg)
