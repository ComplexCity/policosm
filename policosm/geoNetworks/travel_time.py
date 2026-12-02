"""
Travel times on edge tables and reachability from origin nodes.

Replaces the legacy ``addTimeTravelToEdges`` and ``accessible_travelling_zone``
modules (networkx 1.x graphs with lon/lat node attributes).

Created in February 2017 in ComplexCity Lab, rewritten in 2026.
@author: github.com/fpfaende
"""

from __future__ import annotations

import logging
from typing import Iterable, Mapping

import geopandas as gpd
import numpy as np
import pandas as pd

from policosm._backend import shortest_distances
from policosm.geoNetworks.convert import to_compact_graph, validate_edges

logger = logging.getLogger(__name__)

__all__ = [
    "VALID_MODES",
    "DEFAULT_SPEEDS_M_S",
    "DEFAULT_WALK_SPEED_M_S",
    "DEFAULT_CAR_SPEEDS_KMH",
    "add_travel_time",
    "reachable_nodes",
]

VALID_MODES = ("foot", "bicycle", "motorcar")

#: average on-network speeds in metres per second (walk 4.8 km/h, bike 15 km/h, car 30 km/h)
DEFAULT_SPEEDS_M_S = {"foot": 1.33, "bicycle": 4.17, "motorcar": 8.3}

#: off-network pedestrian access speed (m/s)
DEFAULT_WALK_SPEED_M_S = 1.33

#: urban car speeds (km/h) per road level, from the French road-safety observatory (ONISR)
DEFAULT_CAR_SPEEDS_KMH = {0: 3.0, 1: 4.0, 2: 5.0, 3: 30.0, 4: 40.0, 5: 50.0, 6: 70.0, 7: 81.0, 8: 110.0}


def _car_speeds_kmh() -> dict:
    try:  # the reference table lives in policosm.utils.levels
        from policosm.utils.levels import France

        return dict(France["speeds"])
    except (ImportError, KeyError, TypeError):  # pragma: no cover - fallback if utils changes
        return dict(DEFAULT_CAR_SPEEDS_KMH)


def add_travel_time(edges: gpd.GeoDataFrame, mode: str = "foot", speed_m_s: float | None = None,
                    speeds_by_level: Mapping[int, float] | None = None, use_max_speed: bool = False,
                    column: str = "time") -> gpd.GeoDataFrame:
    """
    Add a travel time column (seconds) computed from geometry lengths.

    Speed selection, by priority:

    1. *speed_m_s* — one constant speed for every edge;
    2. *speeds_by_level* (km/h per ``level``), or for ``mode="motorcar"``
       the default urban speeds of :mod:`policosm.utils.levels`; edges whose
       level is missing or unknown use the mode default speed;
    3. the mode default speed (:data:`DEFAULT_SPEEDS_M_S`).

    With *use_max_speed*, a valid ``max_speed`` tag (km/h, > 0) replaces the
    speed for cars and caps it for pedestrians and cyclists.

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table in a projected (metric) CRS.
    mode : {'foot', 'bicycle', 'motorcar'}
    speed_m_s : float, optional
    speeds_by_level : mapping, optional
        ``{level: km/h}``.
    use_max_speed : bool
    column : str
        Name of the new column.

    Returns
    -------
    GeoDataFrame
        A copy of *edges* with the travel time column.
    """
    validate_edges(edges, require_projected=True)
    if mode not in VALID_MODES:
        raise ValueError(f"mode must be one of {VALID_MODES}, got {mode!r}")
    if speed_m_s is not None and speed_m_s <= 0:
        raise ValueError("speed_m_s must be positive")

    default = DEFAULT_SPEEDS_M_S[mode]
    n = len(edges)
    if speed_m_s is not None:
        speed = np.full(n, float(speed_m_s))
    elif speeds_by_level is not None or mode == "motorcar":
        table = dict(speeds_by_level) if speeds_by_level is not None else _car_speeds_kmh()
        if any(value <= 0 for value in table.values()):
            raise ValueError("speeds_by_level values must be positive")
        if "level" in edges.columns:
            speed = edges["level"].map(table).astype(float).to_numpy() / 3.6
            speed = np.where(np.isnan(speed), default, speed)
        else:
            logger.warning("no 'level' column, using the default %s speed", mode)
            speed = np.full(n, default)
    else:
        speed = np.full(n, default)

    if use_max_speed and "max_speed" in edges.columns:
        max_speed = pd.to_numeric(edges["max_speed"], errors="coerce").to_numpy(dtype=float) / 3.6
        valid = np.isfinite(max_speed) & (max_speed > 0)
        if mode == "motorcar":
            speed = np.where(valid, max_speed, speed)
        else:
            speed = np.where(valid, np.minimum(speed, max_speed), speed)

    out = edges.copy()
    out[column] = edges.geometry.length.to_numpy(dtype=float) / speed
    return out


def reachable_nodes(edges: gpd.GeoDataFrame, sources: Iterable, cutoff: float | None = None,
                    weight: str | None = "time", directed: bool = False, offsets: Iterable[float] | None = None,
                    backend: str = "auto") -> pd.Series:
    """
    Shortest travel cost from the closest of *sources* to every reachable node.

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table.
    sources : iterable
        Origin node ids.
    cutoff : float, optional
        Maximum cost; farther nodes are omitted.
    weight : str or None
        Cost column (``None`` = geometry length).
    directed : bool
        Treat each row as the arc ``u -> v``.
    offsets : iterable of float, optional
        Initial cost of every source (e.g. the walk to the network).
    backend : {'auto', 'scipy', 'graph_tool'}

    Returns
    -------
    pandas.Series
        Indexed by node id, sorted by cost, named after *weight*.
    """
    validate_edges(edges)
    sources = list(sources)
    graph = to_compact_graph(edges, weight=weight, directed=directed)
    unknown = [s for s in sources if s not in graph.position]
    if unknown:
        raise KeyError(f"unknown source node(s): {unknown[:5]}")
    if graph.n == 0 or not sources:
        return pd.Series([], dtype=float, name=weight or "length")
    dist = shortest_distances(graph, graph.index_of(sources), offsets=None if offsets is None else list(offsets),
                              cutoff=cutoff, backend=backend)
    mask = np.isfinite(dist)
    result = pd.Series(dist[mask], index=pd.Index(graph.node_ids[mask], name="node_id"), name=weight or "length")
    return result.sort_values(kind="stable")

