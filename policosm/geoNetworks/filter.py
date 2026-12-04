"""
Filtering of edge tables by travel mode, attribute values, road level or area.

Created in February 2017 in ComplexCity Lab, rewritten in 2026.
@author: github.com/fpfaende
"""

from __future__ import annotations

import logging
from typing import Iterable

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from policosm.geoNetworks.convert import validate_edges

logger = logging.getLogger(__name__)

__all__ = ["MODES", "mode_mask", "filter_by_mode", "filter_by_attribute", "filter_by_level", "clip_network"]

MODES = ("foot", "bicycle", "motorcar")


def mode_mask(edges: gpd.GeoDataFrame, mode: str) -> np.ndarray:
    """
    Boolean array telling which edges allow *mode* (column value > 0 / True).

    Missing values and values that are not numbers or booleans count as
    not allowed.
    """
    if mode not in edges.columns:
        raise KeyError(f"edges have no {mode!r} column")
    values = pd.to_numeric(edges[mode].astype(object), errors="coerce").astype(float).to_numpy()
    return np.nan_to_num(values, nan=0.0) > 0


def filter_by_mode(edges: gpd.GeoDataFrame, mode: str, min_safety: int | None = None) -> gpd.GeoDataFrame:
    """
    Keep the edges usable by *mode*.

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table with a boolean/integer column named after the mode.
    mode : {'foot', 'bicycle', 'motorcar'}
    min_safety : int, optional
        Also require ``<mode>_safety >= min_safety`` (foot and bicycle only).

    Returns
    -------
    GeoDataFrame
        A filtered copy.
    """
    validate_edges(edges)
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
    keep = mode_mask(edges, mode)
    if min_safety is not None:
        column = f"{mode}_safety"
        if column not in edges.columns:
            raise KeyError(f"edges have no {column!r} column")
        keep &= edges[column] >= min_safety
    return edges.loc[keep].copy()


def filter_by_attribute(edges: gpd.GeoDataFrame, column: str, values: Iterable | None = None,
                        min: float | None = None, max: float | None = None, exclude: bool = False
                        ) -> gpd.GeoDataFrame:
    """
    Keep the edges whose *column* is in *values* and/or within ``[min, max]``.

    Parameters
    ----------
    edges : GeoDataFrame
    column : str
    values : iterable, optional
        Accepted values.
    min, max : float, optional
        Inclusive bounds.
    exclude : bool
        Invert the selection (remove the matching edges instead).

    Returns
    -------
    GeoDataFrame
    """
    validate_edges(edges)
    if column not in edges.columns:
        raise KeyError(f"edges have no {column!r} column")
    if values is None and min is None and max is None:
        raise ValueError("give at least one of values, min or max")
    series = edges[column]
    keep = series.notna()
    if values is not None:
        keep &= series.isin(list(values))
    if min is not None:
        keep &= series >= min
    if max is not None:
        keep &= series <= max
    if exclude:
        keep = ~keep
    return edges.loc[keep].copy()


def filter_by_level(edges: gpd.GeoDataFrame, min_level: int = 0, max_level: int = 8) -> gpd.GeoDataFrame:
    """Keep the edges whose ``level`` (see :mod:`policosm.utils.levels`) is in ``[min_level, max_level]``."""
    if min_level > max_level:
        raise ValueError("min_level must be lower or equal to max_level")
    return filter_by_attribute(edges, "level", min=min_level, max=max_level)


def clip_network(edges: gpd.GeoDataFrame, area: BaseGeometry | tuple | list, keep_partial: bool = True,
                 cut: bool = False) -> gpd.GeoDataFrame:
    """
    Keep the edges located inside *area*.

    Parameters
    ----------
    edges : GeoDataFrame
    area : shapely geometry or (minx, miny, maxx, maxy)
        Polygon or bounding box in the CRS of *edges*.  The corners of a
        bounding box may be given in any order.
    keep_partial : bool
        Keep edges that intersect the area (True) or only the edges that are
        entirely within it (False).
    cut : bool
        With *keep_partial*, also cut the geometries at the area boundary.
        Cut edges keep their ``u``/``v`` ids, so the result is a drawing,
        not a topologically exact network.

    Returns
    -------
    GeoDataFrame
    """
    validate_edges(edges)
    if isinstance(area, (tuple, list)):
        if len(area) != 4:
            raise ValueError("a bounding box needs 4 values: minx, miny, maxx, maxy")
        x1, y1, x2, y2 = area
        area = box(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
    if not isinstance(area, BaseGeometry):
        raise TypeError("area must be a shapely geometry or a 4-value bounding box")
    shapely.prepare(area)
    if keep_partial:
        clipped = edges.loc[edges.geometry.intersects(area)].copy()
        if cut:
            clipped["geometry"] = clipped.geometry.intersection(area)
            clipped = clipped.loc[~clipped.geometry.is_empty]
        return clipped
    return edges.loc[edges.geometry.within(area)].copy()
