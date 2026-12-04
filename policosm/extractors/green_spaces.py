"""One call extraction of everything green and alive (trees, shrubs, flowers, grass, forests, parks...) from an OSM file."""

from __future__ import annotations

import os

import geopandas as gpd

from policosm.classes.green_spaces import GreenSpaces

__all__ = ['green_spaces']


def green_spaces(filename: str | os.PathLike, points_and_lines: bool = True, project_to_meters: bool = False,
                 epsg: int | None = None) -> gpd.GeoDataFrame:
    """
    Everything alive mapped in an OSM file: forests, woods and single trees, tree rows and tree-lined streets, scrub,
    hedges and shrubs, flowerbeds, grass and meadows, wetlands, orchards, vineyards, allotments and farmland, parks,
    gardens and cemeteries, as polygons, lines and points.

    Parameters
    ----------
    filename : path
    points_and_lines : bool
        Also return points (single trees, shrubs, plants, green tags mapped on nodes) and lines (tree rows, hedges,
        tree-lined streets). False: polygons only.
    project_to_meters : bool
        Project to the most accurate metric CRS of the extract.
    epsg : int, optional
        Target CRS (overrides *project_to_meters*).

    Returns
    -------
    GeoDataFrame
        ``category`` (tree_cover, scrub, flowers, grass, wetland, cultivated, park, plant), the OSM ``key`` and
        ``value``, ``name``, plant attributes (``genus``, ``species``, ``leaf_type``, ``leaf_cycle``, ``height``,
        ``circumference``, ``diameter_crown``, ``denotation``), ``access`` and ``geometry``; see
        :class:`policosm.classes.green_spaces.GreenSpaces`. Features overlap (trees inside parks...): dissolve
        before adding areas.
    """
    handler = GreenSpaces(points_and_lines=points_and_lines)
    handler.apply_file(filename)
    return handler.to_geodataframe(project_to_meters=project_to_meters, epsg=epsg)
