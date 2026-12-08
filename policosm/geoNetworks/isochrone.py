"""
Isochrones: areas reachable within a travel-time budget on a road network.

Workflow
--------
1. :class:`~policosm.geoNetworks.snap_to_network.NetworkSnapper` projects
   every origin on its nearest accessible edge.  Both end nodes of that edge
   are seeded with their access time (walk to the edge + travel along it),
   respecting one-way arcs in directed tables.
2. One multi-source Dijkstra with a cut-off (scipy, or graph_tool when
   available) gives the earliest arrival time at every node.
3. Every edge with a reachable end node is covered from that end, up to the
   point where the budget runs out.  Edges reachable from both ends are
   covered from both sides.  The origin edge is covered from the projected
   point in both travel directions.
4. Each covered piece is buffered asymmetrically: the radius is the distance
   still walkable off-network with the remaining time, capped at
   *max_buffer_m* (the depth of the places served by a street: you cannot walk
   through buildings), so it shrinks to zero at the reachability boundary.
   The union of all buffers is the isochrone.

Created in 2024 in ComplexCity Lab, rewritten in 2026.
@author: github.com/fpfaende
"""

from __future__ import annotations

import logging
from typing import Sequence

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import substring, unary_union

from policosm._backend import build_compact_graph, shortest_distances
from policosm.geoFunctions.linestrings_operation import (  # re-exported for backward compatibility
    asymmetric_line_buffer,
    asymmetric_segment_buffer,
    cut_linestring,
)
from policosm.geoNetworks.convert import validate_edges
from policosm.geoNetworks.snap_to_network import (
    DEFAULT_SPEEDS_M_S,
    DEFAULT_WALK_SPEED_M_S,
    VALID_MODES,
    NetworkSnapper,
    as_points,
)

logger = logging.getLogger(__name__)

__all__ = [
    "IsochroneCalculator",
    "isochrones",
    "covered_piece",
    "cut_linestring",
    "asymmetric_segment_buffer",
    "asymmetric_line_buffer",
]


def covered_piece(line: LineString, t_start: float, cost: float, threshold: float):
    """
    Part of *line* covered when travel starts at its first point at time *t_start*.

    Travelling the full line costs *cost*.  Returns ``(piece, t_end)`` where
    *piece* is the prefix of *line* reached before *threshold* and *t_end*
    the time at its end, or ``None`` when ``t_start >= threshold``.
    """
    if not np.isfinite(t_start) or t_start >= threshold:
        return None
    if cost <= 0 or t_start + cost <= threshold:
        return line, t_start + max(cost, 0.0)
    fraction = (threshold - t_start) / cost
    return substring(line, 0.0, fraction, normalized=True), threshold


def _buffer_piece(line: LineString, t_start: float, t_end: float, threshold: float, speed: float,
                  cap: float = np.inf):
    r0 = min(max(threshold - t_start, 0.0) * speed, cap)
    r1 = min(max(threshold - t_end, 0.0) * speed, cap)
    if line.length == 0:
        return Point(line.coords[0]).buffer(max(r0, r1)) if max(r0, r1) > 0 else None
    if r0 == 0 and r1 == 0:
        return None
    return asymmetric_line_buffer(line, r0, r1)


class IsochroneCalculator:
    """
    Compute isochrone polygons on a road network.

    The compact graph is built once, so repeated calls (many origins, many
    thresholds) are cheap.

    Parameters
    ----------
    gdf : GeoDataFrame
        Edge table (``u``, ``v``, ``geometry`` in a projected CRS, and the
        mode column when *mode* is given).
    mode : {'foot', 'bicycle', 'motorcar'} or None
        Keep only edges with ``gdf[mode] > 0``; ``None`` keeps every edge.
    speed_m_s : float, optional
        On-network speed (defaults per mode: foot 1.33, bicycle 4.17,
        motorcar 8.3 m/s).  Ignored for the edge cost when *weight* is set.
    walk_speed_m_s : float
        Off-network walking speed for the access leg (1.33 m/s).
    buffer_speed_m_s : float, optional
        Speed converting the remaining time into a buffer radius around
        reached roads (default: *walk_speed_m_s*: once the budget is
        spent on the network you can still walk away from the road).
    directed : bool
        Each row is the arc ``u -> v`` (one-way streets respected).
    weight : str, optional
        Column used as edge cost instead of ``length / speed`` (e.g. a
        pre-computed time or a safety-penalised time).
    backend : {'auto', 'scipy', 'graph_tool'}
    max_buffer_m : float or None
        Cap on the buffer radius around reached streets (50 m: the depth of the places a street serves). Without
        a cap (``None``) the access walk at the origin is buffered by the whole budget, so every isochrone
        contains the straight-line disc of radius ``threshold x buffer speed``.

    Examples
    --------
    >>> calc = IsochroneCalculator(edges, mode="bicycle", directed=False)
    >>> polygon = calc.compute(Point(651000, 6862000), threshold_s=900)
    """

    def __init__(self, gdf: gpd.GeoDataFrame, mode: str | None = "foot", speed_m_s: float | None = None,
                 walk_speed_m_s: float = DEFAULT_WALK_SPEED_M_S, directed: bool = True,
                 buffer_speed_m_s: float | None = None, weight: str | None = None, backend: str = "auto",
                 max_buffer_m: float | None = 50.0):
        validate_edges(gdf, require_projected=True)
        if mode is not None and mode not in VALID_MODES:
            raise ValueError(f"mode must be one of {VALID_MODES} or None, got {mode!r}")
        self.mode = mode
        self.speed = speed_m_s if speed_m_s is not None else (
            DEFAULT_SPEEDS_M_S[mode] if mode else DEFAULT_WALK_SPEED_M_S)
        self.walk_speed = walk_speed_m_s
        self.buffer_speed = buffer_speed_m_s if buffer_speed_m_s is not None else walk_speed_m_s
        self.max_buffer = np.inf if max_buffer_m is None else float(max_buffer_m)
        if self.max_buffer < 0:
            raise ValueError("max_buffer_m must be non-negative")
        if min(self.speed, self.walk_speed, self.buffer_speed) <= 0:
            raise ValueError("speeds must be positive")
        self.directed = directed
        self.weight = weight
        self.backend = backend

        self._snapper = NetworkSnapper(gdf, mode=mode, speed_m_s=self.speed, walk_speed_m_s=walk_speed_m_s)
        self.gdf = self._snapper.gdf
        if weight is None:
            self._cost = self.gdf.geometry.length.to_numpy(dtype=float) / self.speed
        else:
            if weight not in self.gdf.columns:
                raise KeyError(f"weight column {weight!r} not found")
            self._cost = self.gdf[weight].to_numpy(dtype=float)
        self._cost_by_label = pd.Series(self._cost, index=self.gdf.index)
        self._u = self.gdf["u"].to_numpy()
        self._v = self.gdf["v"].to_numpy()
        self._graph = build_compact_graph(self._u, self._v, self._cost, directed=directed)
        self._pairs = set(zip(self._u.tolist(), self._v.tolist())) if directed else None

    # ------------------------------------------------------------------ snapping

    def _seeds(self, origins) -> tuple[pd.DataFrame, list, list]:
        """Snap *origins*; return the snap table and the (node, offset) seeds."""
        snaps = self._snapper.snap_many(origins).copy()
        cost = self._cost_by_label.loc[snaps["edge"]].to_numpy()
        fraction = np.divide(snaps["along"].to_numpy(), snaps["edge_length"].to_numpy(),
                             out=np.zeros(len(snaps)), where=snaps["edge_length"].to_numpy() > 0)
        walk = snaps["distance"].to_numpy() / self.walk_speed
        snaps["walk_time"] = walk
        snaps["cost"] = cost
        snaps["fraction"] = fraction
        snaps["to_u"] = walk + fraction * cost
        snaps["to_v"] = walk + (1 - fraction) * cost
        snaps["backward"] = [self._can_go_backward(u, v) for u, v in zip(snaps["u"], snaps["v"])]
        nodes, offsets = [], []
        for row in snaps.itertuples():
            nodes.append(row.v)
            offsets.append(row.to_v)
            if row.backward:
                nodes.append(row.u)
                offsets.append(row.to_u)
        return snaps, nodes, offsets

    def _can_go_backward(self, u, v) -> bool:
        return (not self.directed) or ((v, u) in self._pairs)

    # ------------------------------------------------------------------ search

    def reachable_edges(self, origins, threshold_s: float) -> gpd.GeoDataFrame:
        """
        Edges with at least one end node reachable within *threshold_s*.

        Parameters
        ----------
        origins : Point or sequence of Points / GeoSeries
            Several origins are searched at once (one multi-source run that
            keeps the fastest time per node).
        threshold_s : float
            Budget in seconds (in units of *weight* when a weight is set).

        Returns
        -------
        GeoDataFrame
            Copy of the reached edges with ``time_u`` and ``time_v`` (earliest
            arrival at each end node, ``inf`` when unreached) and ``cost``.
        """
        _, nodes, offsets = self._seeds(origins)
        return self._reachable_from_seeds(nodes, offsets, threshold_s)

    def _reachable_from_seeds(self, nodes, offsets, threshold_s) -> gpd.GeoDataFrame:
        dist = shortest_distances(self._graph, self._graph.index_of(nodes), offsets=offsets, cutoff=threshold_s,
                                  backend=self.backend)
        t_u = dist[self._graph.index_of(self._u)]
        t_v = dist[self._graph.index_of(self._v)]
        mask = (t_u < threshold_s) | (t_v < threshold_s)
        reached = self.gdf.loc[mask].copy()
        reached["time_u"] = t_u[mask]
        reached["time_v"] = t_v[mask]
        reached["cost"] = self._cost[mask]
        return reached

    # ------------------------------------------------------------------ polygons

    def _pieces(self, reached: gpd.GeoDataFrame, snaps: pd.DataFrame, origins: gpd.GeoSeries, threshold_s: float):
        """Yield ``(line, t_start, t_end)`` covered pieces oriented in travel direction."""
        for line, t_u, t_v, cost, u, v in zip(reached.geometry, reached["time_u"], reached["time_v"],
                                              reached["cost"], reached["u"], reached["v"]):
            piece = covered_piece(line, t_u, cost, threshold_s)
            if piece is not None:
                yield piece[0], t_u, piece[1]
            if self._can_go_backward(u, v):
                piece = covered_piece(shapely.reverse(line), t_v, cost, threshold_s)
                if piece is not None:
                    yield piece[0], t_v, piece[1]
        # origin edges: from the projected point towards v (and u when allowed), plus the access walk
        for origin, row in zip(origins, snaps.itertuples()):
            line = self.gdf.geometry.loc[row.edge]
            access = covered_piece(LineString([origin, row.projected]), 0.0, row.walk_time, threshold_s)
            if access is not None:
                yield access[0], 0.0, access[1]
            length = row.edge_length
            if length > 0:
                forward = substring(line, row.along, length)
                piece = covered_piece(forward, row.walk_time, (1 - row.fraction) * row.cost, threshold_s)
                if piece is not None:
                    yield piece[0], row.walk_time, piece[1]
                if row.backward:
                    backward = shapely.reverse(substring(line, 0.0, row.along))
                    piece = covered_piece(backward, row.walk_time, row.fraction * row.cost, threshold_s)
                    if piece is not None:
                        yield piece[0], row.walk_time, piece[1]

    def compute_many(self, origins, threshold_s: float) -> Polygon:
        """
        Isochrone of several origins at once (area reachable from the closest origin).

        Returns
        -------
        Polygon or MultiPolygon
            Empty polygon when *threshold_s* <= 0.
        """
        origins = as_points(origins)
        if threshold_s <= 0 or len(origins) == 0:
            return Polygon()
        snaps, nodes, offsets = self._seeds(origins)
        reached = self._reachable_from_seeds(nodes, offsets, threshold_s)
        buffers = []
        for line, t_start, t_end in self._pieces(reached, snaps, origins, threshold_s):
            polygon = _buffer_piece(line, t_start, t_end, threshold_s, self.buffer_speed, self.max_buffer)
            if polygon is not None and not polygon.is_empty:
                buffers.append(polygon)
        if not buffers:
            return Polygon()
        return unary_union(buffers)

    def compute(self, origin: Point, threshold_s: float) -> Polygon:
        """
        Isochrone polygon reachable from *origin* within *threshold_s* seconds.

        Parameters
        ----------
        origin : Point
            Starting location in the CRS of the edge table.
        threshold_s : float
            Budget in seconds (e.g. ``900`` for 15 minutes).

        Returns
        -------
        Polygon or MultiPolygon
        """
        return self.compute_many([origin], threshold_s)


def isochrones(edges: gpd.GeoDataFrame, origin, thresholds: Sequence[float] = (300, 600, 900),
               mode: str | None = "foot", **kwargs) -> gpd.GeoDataFrame:
    """
    Nested isochrones of *origin* (a Point or several Points) for several budgets.

    Parameters
    ----------
    edges : GeoDataFrame
    origin : Point or sequence of Points
    thresholds : sequence of float
        Budgets in seconds.
    mode : str or None
    **kwargs
        Passed to :class:`IsochroneCalculator` (``directed``, ``speed_m_s``,
        ``weight``...).

    Returns
    -------
    GeoDataFrame
        One row per threshold (sorted ascending) with ``threshold`` and
        ``geometry`` columns, in the CRS of *edges*.
    """
    if len(thresholds) == 0:
        raise ValueError("give at least one threshold")
    calculator = IsochroneCalculator(edges, mode=mode, **kwargs)
    origins = as_points(origin)
    values = sorted(float(t) for t in thresholds)
    polygons = [calculator.compute_many(origins, t) for t in values]
    return gpd.GeoDataFrame({"threshold": values}, geometry=polygons, crs=edges.crs)
