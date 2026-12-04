"""
Snap off-network points to the nearest accessible edge.

An origin (a building, a station, a random location) is never exactly on the
road network.  :class:`NetworkSnapper` finds the nearest edge usable by a
travel mode, projects the point on it and returns the travel time needed to
reach the edge end points: an off-network walk to the projected point plus
an on-network leg *along the edge* to the vertex.

Created in 2024 in ComplexCity Lab, rewritten in 2026.
@author: github.com/fpfaende
"""

from __future__ import annotations

import logging
from typing import Iterable

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import Point

from policosm.geoNetworks.convert import validate_edges
from policosm.geoNetworks.travel_time import DEFAULT_SPEEDS_M_S, DEFAULT_WALK_SPEED_M_S, VALID_MODES

logger = logging.getLogger(__name__)

__all__ = ["NetworkSnapper", "DEFAULT_SPEEDS_M_S", "DEFAULT_WALK_SPEED_M_S", "VALID_MODES", "as_points"]


def as_points(points) -> gpd.GeoSeries:
    """Convert a Point, a sequence of Points, a GeoSeries or a GeoDataFrame to a GeoSeries of points."""
    if isinstance(points, gpd.GeoDataFrame):
        series = points.geometry
    elif isinstance(points, gpd.GeoSeries):
        series = points
    elif isinstance(points, Point):
        series = gpd.GeoSeries([points])
    else:
        series = gpd.GeoSeries(list(points))
    if len(series) and not (series.geom_type == "Point").all():
        raise TypeError("only Point geometries can be snapped")
    return series


class NetworkSnapper:
    """
    Snap points to the nearest edge usable by a travel mode.

    Parameters
    ----------
    gdf : GeoDataFrame
        Edge table with ``u``, ``v``, ``geometry`` (projected CRS) and, when
        *mode* is given, a column named after the mode.
    mode : {'foot', 'bicycle', 'motorcar'} or None
        Only edges with ``gdf[mode] > 0`` are candidates; ``None`` keeps all
        edges.
    speed_m_s : float, optional
        On-network speed (defaults to :data:`DEFAULT_SPEEDS_M_S` of the mode,
        walking speed when *mode* is None).
    walk_speed_m_s : float
        Off-network access speed used for the straight-line leg from the
        point to the edge (1.33 m/s by default, whatever the mode).

    Notes
    -----
    The nearest edge is found with the GeoDataFrame spatial index
    (``sindex.nearest``), which measures the true point-to-line distance,
    so long straight edges whose vertices are far away are found as well.
    """

    def __init__(self, gdf: gpd.GeoDataFrame, mode: str | None = "foot", speed_m_s: float | None = None,
                 walk_speed_m_s: float = DEFAULT_WALK_SPEED_M_S):
        validate_edges(gdf)
        if mode is not None and mode not in VALID_MODES:
            raise ValueError(f"mode must be one of {VALID_MODES} or None, got {mode!r}")
        if walk_speed_m_s <= 0 or (speed_m_s is not None and speed_m_s <= 0):
            raise ValueError("speeds must be positive")

        self.mode = mode
        default = DEFAULT_SPEEDS_M_S[mode] if mode is not None else DEFAULT_WALK_SPEED_M_S
        self.speed = speed_m_s if speed_m_s is not None else default
        self.walk_speed = walk_speed_m_s

        if mode is not None:
            from policosm.geoNetworks.filter import mode_mask

            gdf = gdf[mode_mask(gdf, mode)]
        self.gdf = gdf[~shapely.is_missing(gdf.geometry.to_numpy()) & ~shapely.is_empty(gdf.geometry.to_numpy())].copy()
        if not self.gdf.index.is_unique:
            logger.warning("edge index is not unique; snapping uses a fresh positional index")
            self.gdf = self.gdf.reset_index(drop=True)
        if self.gdf.empty:
            raise ValueError(f"No edges found with {mode} > 0" if mode else "No edges to snap to")
        self._lines = self.gdf.geometry.to_numpy()
        self._lengths = shapely.length(self._lines)
        self._sindex = self.gdf.sindex

    # ------------------------------------------------------------------ core

    def snap_many(self, points) -> pd.DataFrame:
        """
        Snap several points at once.

        Parameters
        ----------
        points : Point, sequence of Points, GeoSeries or GeoDataFrame
            In the CRS of the edge table.

        Returns
        -------
        pandas.DataFrame
            One row per point (same index as *points* when it is a
            GeoSeries/GeoDataFrame) with columns

            * ``edge``: index label of the snapped edge,
            * ``u``, ``v``: its end nodes,
            * ``distance``: point-to-edge distance (off-network leg),
            * ``along``: distance from ``u`` to the projection along the edge,
            * ``edge_length``,
            * ``u_time``, ``v_time``: seconds from the point to ``u`` / ``v``
              (walk to the edge + travel along the edge),
            * ``vertex``, ``time_offset``: the closest end node (along the
              edge) and its time,
            * ``projected``: projected Point on the edge.
        """
        series = as_points(points)
        if len(series) == 0:
            return pd.DataFrame(columns=["edge", "u", "v", "distance", "along", "edge_length", "u_time", "v_time",
                                         "vertex", "time_offset", "projected"])
        geoms = series.to_numpy()
        (input_idx, tree_idx), distances = self._sindex.nearest(geoms, return_all=False, return_distance=True)
        order = np.argsort(input_idx, kind="stable")
        tree_idx, distances = tree_idx[order], distances[order]

        lines = self._lines[tree_idx]
        along = shapely.line_locate_point(lines, geoms)
        lengths = self._lengths[tree_idx]
        projected = shapely.line_interpolate_point(lines, along)
        walk = distances / self.walk_speed
        u_time = walk + along / self.speed
        v_time = walk + (lengths - along) / self.speed
        us = self.gdf["u"].to_numpy()[tree_idx]
        vs = self.gdf["v"].to_numpy()[tree_idx]
        closer_u = along <= lengths - along
        return pd.DataFrame({
            "edge": self.gdf.index.to_numpy()[tree_idx],
            "u": us,
            "v": vs,
            "distance": distances,
            "along": along,
            "edge_length": lengths,
            "u_time": u_time,
            "v_time": v_time,
            "vertex": np.where(closer_u, us, vs),
            "time_offset": np.where(closer_u, u_time, v_time),
            "projected": projected,
        }, index=series.index)

    def snap(self, point: Point, k_candidates: int | None = None):
        """
        Snap *point* to the nearest accessible edge.

        Parameters
        ----------
        point : Point
        k_candidates : int, optional
            Ignored; kept for backward compatibility (the spatial index
            returns the exact nearest edge).

        Returns
        -------
        vertex_id
            Id of the edge end node that is closest along the edge.
        time_offset_s : float
            Seconds from *point* to that vertex: off-network walk to the
            projected point plus the on-network arc length.
        edge_index
            Index label of the snapped edge.
        projected_point : Point
        """
        row = self.snap_many([point]).iloc[0]
        return row["vertex"], float(row["time_offset"]), row["edge"], row["projected"]

    def snap_both_vertices(self, point: Point, k_candidates: int | None = None):
        """
        Snap *point* and return the travel times to **both** edge end nodes.

        Returns
        -------
        u_id, u_time_offset_s, v_id, v_time_offset_s, edge_index, projected_point
        """
        row = self.snap_many([point]).iloc[0]
        return (row["u"], float(row["u_time"]), row["v"], float(row["v_time"]), row["edge"], row["projected"])

    def nearest_edges(self, points: Iterable) -> pd.Series:
        """Index label of the nearest edge of every point."""
        return self.snap_many(points)["edge"]
