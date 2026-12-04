"""
Extent and envelope of extracted layers (roads, buildings, ...).

Replaces the legacy ``getRoadsBoundaries`` / ``getBuildingsBoundaries`` that
looped over networkx-1 node attributes and GeoJSON dictionaries.
"""

from __future__ import annotations

import geopandas as gpd
import shapely
from shapely.geometry import Polygon, box
from shapely.geometry.base import BaseGeometry

__all__ = ["bounds", "envelope", "network_boundary"]


def bounds(gdf: gpd.GeoDataFrame | gpd.GeoSeries) -> list[float]:
    """
    Total bounds ``[minx, miny, maxx, maxy]`` of a GeoDataFrame/GeoSeries.

    Raises ``ValueError`` when there is no geometry.
    """
    geoms = gdf.geometry
    geoms = geoms[~(geoms.isna() | geoms.is_empty)]
    if len(geoms) == 0:
        raise ValueError("cannot compute bounds of an empty layer")
    return [float(v) for v in geoms.total_bounds]


def envelope(gdf: gpd.GeoDataFrame | gpd.GeoSeries, method: str = "bbox", buffer: float = 0.0,
             ratio: float = 0.3) -> BaseGeometry:
    """
    A single polygon enclosing every geometry of *gdf*.

    Parameters
    ----------
    method : {"bbox", "convex", "concave"}
        Bounding box, convex hull, or concave hull (shapely 2,
        ``ratio`` in [0, 1]: 1 gives the convex hull, smaller is tighter).
    buffer : float
        Outward buffer distance in CRS units (0 keeps the raw envelope).
    """
    geoms = gdf.geometry
    geoms = geoms[~(geoms.isna() | geoms.is_empty)]
    if len(geoms) == 0:
        raise ValueError("cannot compute the envelope of an empty layer")
    collection = shapely.GeometryCollection(list(geoms))
    if method == "bbox":
        shape: BaseGeometry = box(*geoms.total_bounds)
    elif method == "convex":
        shape = collection.convex_hull
    elif method == "concave":
        if not 0 <= ratio <= 1:
            raise ValueError("ratio must be in [0, 1]")
        shape = shapely.concave_hull(shapely.MultiPoint(shapely.get_coordinates(geoms.to_numpy())), ratio=ratio)
    else:
        raise ValueError("method must be 'bbox', 'convex' or 'concave'")
    if buffer:
        shape = shape.buffer(buffer)
    return shape


def network_boundary(edges: gpd.GeoDataFrame, method: str = "convex", buffer: float = 0.0,
                     ratio: float = 0.3) -> gpd.GeoDataFrame:
    """Envelope of a network as a one-row GeoDataFrame in the CRS of *edges* (``area`` column added)."""
    shape = envelope(edges, method=method, buffer=buffer, ratio=ratio)
    if not isinstance(shape, Polygon) and shape.geom_type not in ("Polygon", "MultiPolygon"):
        shape = shape.buffer(max(buffer, 1e-9))
    return gpd.GeoDataFrame({"method": [method], "area": [shape.area]}, geometry=[shape], crs=edges.crs)
