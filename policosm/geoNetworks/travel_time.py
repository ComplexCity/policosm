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
    "URBAN_CAR_LIMITS_KMH",
    "CAR_TRAFFIC_FACTORS",
    "CONTROL_DELAYS_S",
    "add_travel_time",
    "car_travel_time",
    "reachable_nodes",
]

VALID_MODES = ("foot", "bicycle", "motorcar")

#: average on-network speeds in metres per second (walk 4.8 km/h, bike 15 km/h, car 30 km/h)
DEFAULT_SPEEDS_M_S = {"foot": 1.33, "bicycle": 4.17, "motorcar": 8.3}

#: off-network pedestrian access speed (m/s)
DEFAULT_WALK_SPEED_M_S = 1.33

#: speed limit (km/h) of urban roads without a ``maxspeed`` tag (French urban defaults:
#: 50 km/h in built-up areas, 30 km/h on residential streets, 20 km/h in living streets)
URBAN_CAR_LIMITS_KMH = {
    "motorway": 90.0, "motorway_link": 50.0, "trunk": 70.0, "trunk_link": 50.0,
    "primary": 50.0, "primary_link": 50.0, "secondary": 50.0, "secondary_link": 50.0,
    "tertiary": 50.0, "tertiary_link": 50.0, "unclassified": 30.0, "residential": 30.0, "road": 30.0,
    "living_street": 20.0, "service": 20.0, "track": 20.0, "default": 30.0,
}

#: average running speed / speed limit between junctions in daytime urban traffic (acceleration,
#: parking manoeuvres, congestion).  Assumptions to calibrate with observed speeds (floating car
#: data, household travel surveys); delays at junctions come on top (:data:`CONTROL_DELAYS_S`)
CAR_TRAFFIC_FACTORS = {
    "motorway": 0.7, "motorway_link": 0.6, "trunk": 0.6, "trunk_link": 0.6,
    "primary": 0.55, "primary_link": 0.55, "secondary": 0.55, "secondary_link": 0.55,
    "tertiary": 0.6, "tertiary_link": 0.6, "unclassified": 0.65, "residential": 0.65, "road": 0.65,
    "living_street": 0.6, "service": 0.5, "track": 0.5, "default": 0.6,
}

#: mean delay (s) for a car crossing a node: traffic lights (mean red wait plus braking and
#: acceleration), stop and give-way signs, and junctions without control
CONTROL_DELAYS_S = {"traffic_signals": 20.0, "stop": 8.0, "give_way": 4.0, "mini_roundabout": 5.0,
                    "junction": 2.0}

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


def _signal_shares(edges: gpd.GeoDataFrame, signal_nodes: list, radius: float) -> pd.Series:
    """
    Share of the signal delay paid at each signal node.

    OSM maps one signalised intersection with one node per approach (about
    three in Lyon).  Nodes closer than *radius* form one intersection; a
    car going through it passes two of them (its own approach and the
    opposite one), so each node of a group costs half of the delay and the
    intersection about one wait.  An isolated signal costs a full wait.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    from policosm.geoNetworks.convert import nodes_from_edges

    xy = nodes_from_edges(edges).reindex(signal_nodes)[["x", "y"]].dropna()
    if radius <= 0 or len(xy) < 2:
        return pd.Series(1.0, index=xy.index)
    pairs = cKDTree(xy.to_numpy()).query_pairs(radius, output_type="ndarray")
    n = len(xy)
    graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n))
    _, labels = connected_components(graph, directed=False)
    size = np.bincount(labels)[labels]
    return pd.Series(1.0 / np.minimum(size, 2), index=xy.index)


def _node_delays(edges: gpd.GeoDataFrame, controls: Mapping, delays: Mapping[str, float],
                 signal_radius: float = 30.0) -> pd.Series:
    """Delay (s) of every node: its traffic control, or the junction delay where >= 3 streets meet."""
    u, v = edges["u"].to_numpy(), edges["v"].to_numpy()
    pairs = pd.DataFrame({"a": np.concatenate([u, v]), "b": np.concatenate([v, u])}).drop_duplicates()
    degree = pairs.groupby("a").size()
    delay = pd.Series(np.where(degree.to_numpy() >= 3, float(delays.get("junction", 0.0)), 0.0), index=degree.index)
    known = pd.Series({node: float(delays.get(control, 0.0)) for node, control in dict(controls).items()
                       if isinstance(control, str)}, dtype=float)
    known = known[known.index.isin(delay.index)]
    signals = [node for node in known.index if controls[node] == "traffic_signals"]
    if signals:
        shares = _signal_shares(edges, signals, signal_radius)
        known.loc[shares.index] = known.loc[shares.index] * shares
    delay.loc[known.index] = known.to_numpy()
    return delay


def car_travel_time(edges: gpd.GeoDataFrame, nodes: gpd.GeoDataFrame | None = None, controls: Mapping | None = None,
                    directed: bool = False, limits_kmh: Mapping[str, float] | None = None,
                    traffic_factors: Mapping[str, float] | None = None, delays_s: Mapping[str, float] | None = None,
                    use_max_speed: bool = True, signal_radius: float = 30.0,
                    column: str = "time") -> gpd.GeoDataFrame:
    """
    Realistic urban car travel time (seconds): running time plus delays at junctions.

    ``time = length / (limit * traffic_factor) + delays``

    * **limit**: the ``max_speed`` tag when valid (> 0), else the default
      limit of the ``highway`` value (:data:`URBAN_CAR_LIMITS_KMH`);
    * **traffic factor**: average running speed over the limit in daytime
      traffic, per ``highway`` value (:data:`CAR_TRAFFIC_FACTORS`);
    * **delays**: each node crossed costs the delay of its traffic control
      (``traffic_signals``, ``stop``, ``give_way``, ``mini_roundabout``), or
      the ``junction`` delay where three or more streets meet
      (:data:`CONTROL_DELAYS_S`).  A directed arc pays the delay of its
      end node ``v``; an undirected edge pays half of the delays of ``u``
      and ``v``.  Signal nodes closer than *signal_radius* are one
      intersection (OSM maps one node per approach): their delay is
      shared so that crossing it costs about one wait.  Nodes merged by
      simplification (``path`` column) are
      paid too, so signals on degree-2 nodes are not lost.

    Speed limits alone (the default of :func:`add_travel_time`) let a car
    cross a city like Lyon in less than ten minutes; with these defaults
    the average door-to-door speed of urban trips is closer to observed
    values (15-25 km/h).  Every table can be overridden.

    Parameters
    ----------
    edges : GeoDataFrame
        Car edges in a projected CRS (filter them first, e.g.
        ``filter.filter_by_mode(edges, "motorcar")``).
    nodes : GeoDataFrame, optional
        Node table with a ``control`` column (the node table of
        :class:`policosm.classes.roads.Roads` / ``roads_network``).
    controls : mapping, optional
        ``{node_id: control}``; overrides *nodes*.
    directed : bool
        Rows are arcs ``u -> v``.
    limits_kmh, traffic_factors, delays_s : mapping, optional
        Entries overriding the default tables (key ``"default"`` for
        highway values not listed).
    use_max_speed : bool
        Use the ``max_speed`` column when valid.
    signal_radius : float
        Distance (m) grouping signal nodes into one intersection (0: no grouping).
    column : str
        Name of the new column.

    Returns
    -------
    GeoDataFrame
        A copy of *edges* with *column* plus ``speed_kmh`` (running speed) and
        ``delay`` (seconds of junction delays included in *column*).
    """
    validate_edges(edges, require_projected=True)
    limits = {**URBAN_CAR_LIMITS_KMH, **dict(limits_kmh or {})}
    factors = {**CAR_TRAFFIC_FACTORS, **dict(traffic_factors or {})}
    delays = {**CONTROL_DELAYS_S, **dict(delays_s or {})}
    for name, table in (("limits_kmh", limits), ("traffic_factors", factors)):
        if any(not np.isfinite(x) or x <= 0 for x in table.values()):
            raise ValueError(f"{name} values must be positive")
    if any(not np.isfinite(x) or x < 0 for x in delays.values()):
        raise ValueError("delays_s values must be non-negative")

    highway = edges["highway"] if "highway" in edges.columns else pd.Series("default", index=edges.index)
    limit = highway.map(limits).fillna(limits["default"]).to_numpy(dtype=float)
    if use_max_speed and "max_speed" in edges.columns:
        tagged = pd.to_numeric(edges["max_speed"], errors="coerce").to_numpy(dtype=float)
        limit = np.where(np.isfinite(tagged) & (tagged > 0), tagged, limit)
    speed_kmh = limit * highway.map(factors).fillna(factors["default"]).to_numpy(dtype=float)

    if controls is None:
        controls = {}
        if nodes is not None and "control" in nodes.columns:
            known = nodes["control"].dropna()
            controls = dict(zip(known.index, known))
    node_delay = _node_delays(edges, controls, delays, signal_radius)
    d_u = node_delay.reindex(edges["u"].to_numpy()).fillna(0.0).to_numpy()
    d_v = node_delay.reindex(edges["v"].to_numpy()).fillna(0.0).to_numpy()
    delay = d_v if directed else (d_u + d_v) / 2.0
    if "path" in edges.columns:
        def interior(path):
            if not isinstance(path, (list, tuple, np.ndarray)) or len(path) < 3:
                return 0.0
            return float(sum(delays.get(controls.get(n), 0.0) for n in path[1:-1] if n in controls))
        delay = delay + edges["path"].map(interior).to_numpy(dtype=float)

    out = edges.copy()
    out["speed_kmh"] = speed_kmh
    out["delay"] = delay
    out[column] = edges.geometry.length.to_numpy(dtype=float) / (speed_kmh / 3.6) + delay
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

