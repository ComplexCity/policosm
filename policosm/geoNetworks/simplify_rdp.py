"""
Geometric simplification of edge geometries (Ramer–Douglas–Peucker).

Unlike :mod:`policosm.geoNetworks.simplify`, which removes *nodes*, this module
removes *shape points* inside edge geometries to lighten drawings and speed
up geometric operations.  Edge end points are always preserved, so the
network topology is unchanged.  It replaces the legacy ``simplifyRDP``
module (networkx 1.x and the ``rdp`` package).

Created in February 2017 in ComplexCity Lab, rewritten in 2026.
@author: github.com/fpfaende
"""

from __future__ import annotations

import logging

import geopandas as gpd
import shapely

from policosm.geoNetworks.convert import validate_edges

logger = logging.getLogger(__name__)

__all__ = ["simplify_geometries"]


def simplify_geometries(edges: gpd.GeoDataFrame, tolerance: float, preserve_topology: bool = True
                        ) -> gpd.GeoDataFrame:
    """
    Simplify every edge geometry with the Douglas–Peucker algorithm.

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table.
    tolerance : float
        Maximum distance (CRS units) between the original and the simplified
        line.  ``0`` keeps every point except exact duplicates/collinear ones.
    preserve_topology : bool
        Avoid self-intersections created by the simplification (slower).

    Returns
    -------
    GeoDataFrame
        A copy with simplified geometries; the first and last coordinates of
        every line are unchanged.
    """
    validate_edges(edges)
    if tolerance < 0:
        raise ValueError("tolerance must be non-negative")
    out = edges.copy()
    geoms = edges.geometry.to_numpy()
    simplified = shapely.simplify(geoms, tolerance, preserve_topology=preserve_topology)
    # Douglas-Peucker always keeps the first and last coordinates of a line
    out[edges.geometry.name] = simplified
    removed = int((shapely.get_num_coordinates(geoms) - shapely.get_num_coordinates(simplified)).sum())
    logger.debug("simplify_geometries removed %d shape points", removed)
    return out
