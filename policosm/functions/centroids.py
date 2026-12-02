"""
Centroids of buildings and road networks.

Replaces ``getCentroidFromBuildingsPolygons`` and ``getCentroidFromRoadsGraph``
(GeoJSON / networkx-1 based).  Use a projected CRS: centroids and areas in
degrees are distorted.
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import Point

__all__ = ["centroids", "weighted_centroid", "buildings_centroid", "roads_centroid"]


def _valid(gdf):
    geoms = gdf.geometry
    mask = ~(geoms.isna() | geoms.is_empty)
    return gdf[mask]


def centroids(gdf: gpd.GeoDataFrame) -> gpd.GeoSeries:
    """Centroid of every geometry (GeoSeries aligned with *gdf*)."""
    return gdf.geometry.centroid


def weighted_centroid(points, weights=None) -> Point:
    """
    Weighted mean location of *points* (GeoSeries of Points or (n, 2) array).

    Raises ``ValueError`` on empty input or when the weights sum to 0.
    """
    if isinstance(points, np.ndarray) and points.dtype != object:
        xy = points.astype(float).reshape(-1, 2)
    else:
        geoms = points.geometry if hasattr(points, "geometry") else points
        xy = shapely.get_coordinates(np.asarray(geoms, dtype=object))
    if len(xy) == 0:
        raise ValueError("no points")
    w = np.ones(len(xy)) if weights is None else np.asarray(weights, dtype=float)
    if len(w) != len(xy):
        raise ValueError("weights and points must have the same length")
    if w.sum() <= 0:
        raise ValueError("weights must sum to a positive value")
    x, y = np.average(xy[:, 0], weights=w), np.average(xy[:, 1], weights=w)
    return Point(x, y)


def buildings_centroid(buildings: gpd.GeoDataFrame, weight: str | None = "area") -> Point:
    """
    Centre of a set of buildings.

    Parameters
    ----------
    weight : {"area", None} or column name
        ``"area"`` weights each building centroid by its footprint area
        (or by ``area * levels`` if you pass a precomputed column), ``None``
        gives every building the same weight.
    """
    valid = _valid(buildings)
    if len(valid) == 0:
        raise ValueError("no building geometry")
    if weight is None:
        w = None
    elif weight == "area" and "area" not in valid.columns:
        w = valid.geometry.area.to_numpy()
    else:
        w = valid[weight].to_numpy(dtype=float)
    return weighted_centroid(valid.geometry.centroid, w)


def roads_centroid(edges: gpd.GeoDataFrame) -> Point:
    """Length-weighted centre of a road network (each edge counts by its length at its midpoint)."""
    valid = _valid(edges)
    if len(valid) == 0:
        raise ValueError("no road geometry")
    lengths = valid.geometry.length.to_numpy()
    if lengths.sum() == 0:
        return weighted_centroid(valid.geometry.centroid)
    mids = valid.geometry.interpolate(0.5, normalized=True)
    return weighted_centroid(mids, lengths)
