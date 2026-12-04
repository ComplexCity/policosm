"""
Nearest-neighbour helpers between GeoDataFrames.

* :func:`nearest` — exact nearest geometry (any geometry type) with the
  spatial index of geopandas.
* :func:`ckdnearest` — fast approximate nearest *vertex* search with a
  KD-tree (the notebook approach); exact for points, approximate for lines.
* :func:`nearest_node` — nearest point of a node table to one location.

Created in February 2017 in ComplexCity Lab, @author: github.com/fpfaende
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy.spatial import cKDTree
from shapely.geometry import Point

__all__ = ["nearest", "ckdnearest", "nearest_node"]


def nearest(gdf_a: gpd.GeoDataFrame, gdf_b: gpd.GeoDataFrame, columns: list | None = None,
            max_distance: float | None = None, distance_column: str = "nearest_distance") -> gpd.GeoDataFrame:
    """
    Attach to every row of *gdf_a* the nearest geometry of *gdf_b*.

    Parameters
    ----------
    gdf_a, gdf_b : GeoDataFrame
        Must share the same CRS (a projected one for metric distances).
    columns : list of str, optional
        Columns of *gdf_b* to copy (default: none, only the index).
    max_distance : float, optional
        Rows of *gdf_a* farther than this get ``NaN`` / no match.
    distance_column : str
        Name of the distance column.

    Returns
    -------
    GeoDataFrame
        Copy of *gdf_a* with ``nearest_index`` (index label in *gdf_b*), the
        distance and the requested columns.  Ties keep the first match so
        the output has exactly ``len(gdf_a)`` rows.
    """
    if gdf_a.crs != gdf_b.crs:
        raise ValueError(f"CRS mismatch: {gdf_a.crs} != {gdf_b.crs}")
    result = gdf_a.copy()
    columns = list(columns or [])
    result["nearest_index"] = pd.Series(np.nan, index=result.index, dtype=object)
    result[distance_column] = np.nan
    for col in columns:
        result[col] = pd.Series(np.nan, index=result.index, dtype=object)
    if len(gdf_a) == 0 or len(gdf_b) == 0:
        return result
    (idx_a, idx_b), dist = gdf_b.sindex.nearest(gdf_a.geometry, return_all=False, return_distance=True,
                                                max_distance=max_distance)
    labels_a = gdf_a.index[idx_a]
    result.loc[labels_a, "nearest_index"] = gdf_b.index[idx_b].to_numpy()
    result.loc[labels_a, distance_column] = dist
    for col in columns:
        result.loc[labels_a, col] = gdf_b[col].to_numpy()[idx_b]
        if pd.api.types.is_numeric_dtype(gdf_b[col]):
            result[col] = pd.to_numeric(result[col])
    return result


def ckdnearest(gdf_a: gpd.GeoDataFrame, gdf_b: gpd.GeoDataFrame, gdf_b_cols: list | None = None) -> gpd.GeoDataFrame:
    """
    Nearest vertex search with a KD-tree (fast, approximate for lines).

    Every point of *gdf_a* (centroids are used for non-point geometries) is
    matched with the geometry of *gdf_b* owning the closest *vertex*.  For
    long straight lines with distant vertices, prefer :func:`nearest`.

    Returns a copy of *gdf_a* (reset index) with ``nearest_index``, ``dist``
    and the columns *gdf_b_cols* of the matched rows.
    """
    gdf_b_cols = list(gdf_b_cols or [])
    a_geoms = gdf_a.geometry
    if not (a_geoms.geom_type == "Point").all():
        a_geoms = a_geoms.centroid
    a = shapely.get_coordinates(a_geoms.to_numpy())
    b_geoms = gdf_b.geometry.to_numpy()
    b, owner = shapely.get_coordinates(b_geoms, return_index=True)
    if len(a) == 0 or len(b) == 0:
        raise ValueError("both GeoDataFrames must contain geometries")
    dist, idx = cKDTree(b).query(a, k=1)
    rows = owner[idx]
    out = gdf_a.reset_index(drop=True).copy()
    out["nearest_index"] = gdf_b.index.to_numpy()[rows]
    for col in gdf_b_cols:
        out[col] = gdf_b[col].to_numpy()[rows]
    out["dist"] = dist
    return out


def nearest_node(point: Point | tuple, nodes: gpd.GeoDataFrame) -> tuple[float, object]:
    """
    Nearest node of a node table to *point*.

    Parameters
    ----------
    point : Point or (x, y)
    nodes : GeoDataFrame
        Point geometries indexed by node id.

    Returns
    -------
    (distance, node_id)
    """
    if len(nodes) == 0:
        raise ValueError("nodes is empty")
    if not isinstance(point, Point):
        point = Point(point)
    coords = shapely.get_coordinates(nodes.geometry.to_numpy())
    d = np.hypot(coords[:, 0] - point.x, coords[:, 1] - point.y)
    i = int(np.argmin(d))
    return float(d[i]), nodes.index[i]
