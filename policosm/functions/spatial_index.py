"""
Spatial index helpers.

Replaces ``getRtree`` (an ``rtree`` index built from networkx-1 node
attributes) with shapely 2 STR-trees, which are what geopandas ``.sindex``
uses, so no extra dependency is needed.
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.strtree import STRtree

__all__ = ["spatial_index", "query", "nearest_geometries"]


def spatial_index(gdf: gpd.GeoDataFrame | gpd.GeoSeries) -> STRtree:
    """STR-tree over the geometries of *gdf* (positions follow the row order)."""
    return STRtree(gdf.geometry.to_numpy())


def query(gdf: gpd.GeoDataFrame, geometry, predicate: str | None = "intersects") -> gpd.GeoDataFrame:
    """
    Rows of *gdf* whose geometry satisfies *predicate* with *geometry*: ``row.<predicate>(geometry)``.

    ``query(buildings, circle, "within")`` returns the buildings inside the circle. *predicate* is a shapely
    binary predicate (``intersects``, ``within``, ``contains``, ``covers``, ``covered_by``, ``touches``,
    ``crosses``, ``overlaps``, ``contains_properly``). With ``predicate=None`` only bounding boxes are compared
    (fast filter).
    """
    positions = np.sort(gdf.sindex.query(geometry, predicate=None))
    candidates = gdf.iloc[positions]
    if predicate is None or not len(candidates):
        return candidates
    test = getattr(candidates.geometry, predicate, None)
    if test is None:
        raise ValueError(f"unknown predicate {predicate!r}")
    return candidates[np.asarray(test(geometry), dtype=bool)]


def nearest_geometries(gdf: gpd.GeoDataFrame, geometries, max_distance: float | None = None) -> pd.DataFrame:
    """
    Nearest row of *gdf* for each of *geometries*.

    Returns
    -------
    DataFrame
        One row per input geometry (ties keep the first match) with
        ``input_position``, ``index`` (label in *gdf*) and ``distance``;
        inputs with no match within *max_distance* are dropped.
    """
    geoms = np.asarray(geometries.geometry if hasattr(geometries, "geometry") else geometries, dtype=object)
    if len(gdf) == 0 or len(geoms) == 0:
        return pd.DataFrame({"input_position": [], "index": [], "distance": []})
    tree = spatial_index(gdf)
    (inp, pos), dist = tree.query_nearest(geoms, max_distance=max_distance, return_distance=True, all_matches=False)
    return pd.DataFrame({"input_position": inp, "index": gdf.index.to_numpy()[pos], "distance": dist})
