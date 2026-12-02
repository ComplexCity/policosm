"""
Multimodal (walk + public transport) network.

Created in June 2018 in ComplexCity Lab, rewritten in 2026.
@author: github.com/fpfaende

The network is a directed policosm edge table where every row carries a
travel ``time`` in seconds and a ``kind``:

``walk``
    pedestrian street segments, in both directions
    (``time = length / walk_speed``).
``connector``
    the branch between a physical stop and the street, in both directions.
    Stops are linked exactly like buildings: the nearest walkable edge is
    split at the projection of the stop
    (:func:`policosm.geoNetworks.add_nodes.add_nodes`).  Stops that are
    already walk nodes need no connector.
``board``
    physical stop -> route-stop node; ``time`` is the expected waiting time
    (half the headway when the route has an ``interval`` tag, otherwise a
    per-mode default).
``ride``
    route-stop node -> next route-stop node of the same route
    (``time = travel_time`` of the transit edge).
``alight``
    route-stop node -> physical stop, ``time = 0``.

Each (route, stop) pair is a node of its own, so changing line costs a new
waiting time while staying on the same vehicle does not.  These *route-stop*
nodes get fresh integer ids larger than every id of the input tables; the
mapping is available in :attr:`MultimodalNetwork.route_stops`.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy.spatial import cKDTree
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry

from policosm._backend import build_compact_graph, shortest_distances
from policosm.geoNetworks.add_nodes import add_nodes
from policosm.geoNetworks.components import connect_components
from policosm.geoNetworks.convert import nodes_from_edges, validate_edges

logger = logging.getLogger(__name__)

__all__ = ["DEFAULT_WALK_SPEED_M_S", "DEFAULT_WAITING_TIMES_S", "EDGE_KINDS", "KIND_LAYERS", "MultimodalNetwork"]

DEFAULT_WALK_SPEED_M_S = 1.33

#: expected waiting time in seconds when the route has no ``interval`` tag
DEFAULT_WAITING_TIMES_S = {
    "bus": 450.0,
    "trolleybus": 450.0,
    "tram": 300.0,
    "light_rail": 300.0,
    "subway": 120.0,
    "monorail": 120.0,
    "train": 600.0,
    "ferry": 900.0,
    "funicular": 300.0,
    "default": 450.0,
}

EDGE_KINDS = ("walk", "connector", "board", "ride", "alight")

_COLUMNS = ["u", "v", "kind", "mode", "route_id", "length", "time", "geometry"]
#: layer of each edge kind (see policosm.geoNetworks.layers)
KIND_LAYERS = {"walk": "road", "ride": "transit", "connector": "virtual", "board": "virtual", "alight": "virtual"}


def _check_ids(*arrays) -> None:
    for array in arrays:
        if len(array) and not pd.api.types.is_integer_dtype(np.asarray(array)):
            raise TypeError("node ids of the walk and transit tables must be integers")


class MultimodalNetwork:
    """
    Combine a walking network with public transport into one time-weighted graph.

    Parameters
    ----------
    walk_speed : float
        Pedestrian speed in m/s (default 1.33 m/s, 4.8 km/h).
    waiting_times : dict, optional
        Expected waiting time in seconds per mode, overriding
        :data:`DEFAULT_WAITING_TIMES_S` (key ``"default"`` for unknown modes).
    max_connection_distance : float or None
        Stops farther than this (metres) from every walkable edge are left
        unconnected (they are logged and listed in :attr:`unconnected_stops`);
        ``None`` links every stop.
    foot_column : str
        Column of the walk table telling if pedestrians are allowed; rows
        where it is falsy or <= 0 are dropped.  Ignored if absent.
    connect_walk_components : bool
        Join every walking component to the main one with ``virtual``
        connectors (:func:`policosm.geoNetworks.components.connect_components`)
        so that every walk node, building and stop can be reached on foot.

    Attributes
    ----------
    edges : GeoDataFrame
        The multimodal edge table (see module documentation).
    route_stops : DataFrame
        Indexed by route-stop node id: ``route_id``, ``stop_id``,
        ``sequence``, ``mode``.
    unconnected_stops : list
        Physical stop ids that could not be linked to the walk network.
    stop_links : DataFrame
        Output mapping of :func:`~policosm.geoNetworks.add_nodes.add_nodes`
        for the stops (indexed by stop id: ``node_id``, ``edge``,
        ``projection_node``, ``distance``).

    Examples
    --------
    >>> network = MultimodalNetwork().build(walk_edges, transport.transit_edges)  # doctest: +SKIP
    >>> times = network.travel_times([origin_node], cutoff=1800)  # doctest: +SKIP
    """

    def __init__(self, walk_speed: float = DEFAULT_WALK_SPEED_M_S, waiting_times: dict | None = None,
                 max_connection_distance: float | None = 300.0, foot_column: str = "foot",
                 connect_walk_components: bool = True):
        if walk_speed <= 0:
            raise ValueError("walk_speed must be positive")
        if max_connection_distance is not None and max_connection_distance < 0:
            raise ValueError("max_connection_distance must be non-negative")
        self.walk_speed = float(walk_speed)
        self.waiting_times = {**DEFAULT_WAITING_TIMES_S, **(waiting_times or {})}
        self.max_connection_distance = None if max_connection_distance is None else float(max_connection_distance)
        self.foot_column = foot_column
        self.connect_walk_components = bool(connect_walk_components)
        self.stop_links: pd.DataFrame | None = None
        self.edges: gpd.GeoDataFrame | None = None
        self.route_stops: pd.DataFrame | None = None
        self.unconnected_stops: list = []
        self._walk_nodes: gpd.GeoDataFrame | None = None
        self._walk_tree: cKDTree | None = None
        self._graph = None

    # -- building ------------------------------------------------------------

    def waiting_time(self, mode: str, headway: float | None = None) -> float:
        """Expected waiting time (s): half of *headway* when known, else the per-mode default."""
        if headway is not None and np.isfinite(headway) and headway > 0:
            return float(headway) / 2.0
        return float(self.waiting_times.get(mode, self.waiting_times["default"]))

    def _walkable(self, walk_edges: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
        """Rows of *walk_edges* open to pedestrians, joined into one component if requested."""
        walk = walk_edges
        if self.foot_column in walk.columns:
            values = walk[self.foot_column].map(lambda x: float(x) if isinstance(x, (bool, int, float, np.number))
                                                else np.nan)
            allowed = values.fillna(0.0) > 0
            walk = walk.loc[allowed.to_numpy()]
        if self.connect_walk_components and len(walk):
            walk = connect_components(walk)
        return walk

    def _link_stops(self, walk: gpd.GeoDataFrame, stop_points: dict) -> gpd.GeoDataFrame:
        """Branch every stop that is not a walk node to its nearest walkable edge (like buildings)."""
        self.unconnected_stops = []
        walk_ids = set(walk["u"]).union(walk["v"])
        candidates = {stop: point for stop, point in stop_points.items() if stop not in walk_ids}
        empty = pd.DataFrame(columns=["node_id", "edge", "projection_node", "distance"])
        self.stop_links = empty
        if not candidates:
            return walk.assign(_stop_branch=False)
        if len(walk) == 0:
            self.unconnected_stops = list(candidates)
            logger.warning("%d stops left unconnected: empty walk network", len(candidates))
            return walk.assign(_stop_branch=False)
        points = gpd.GeoSeries([Point(p) for p in candidates.values()], index=list(candidates), crs=walk.crs)
        linked, mapping = add_nodes(walk.assign(_stop_branch=False), points, point_ids=list(candidates),
                                    max_distance=self.max_connection_distance,
                                    connector_attributes={"_stop_branch": True})
        mapping.index.name = "stop_id"
        self.stop_links = mapping
        self.unconnected_stops = mapping.index[mapping["node_id"].isna()].tolist()
        if self.unconnected_stops:
            logger.warning("%d stops farther than %.0f m from the walk network were not connected: %s",
                           len(self.unconnected_stops), self.max_connection_distance, self.unconnected_stops[:10])
        linked["_stop_branch"] = linked["_stop_branch"].fillna(False).astype(bool)
        return linked

    def _walk_table(self, walk: gpd.GeoDataFrame) -> pd.DataFrame:
        geoms = walk.geometry.to_numpy()
        lengths = shapely.length(geoms)
        forward = pd.DataFrame({"u": walk["u"].to_numpy(), "v": walk["v"].to_numpy(), "geometry": geoms,
                                "length": lengths})
        backward = pd.DataFrame({"u": walk["v"].to_numpy(), "v": walk["u"].to_numpy(),
                                 "geometry": shapely.reverse(geoms), "length": lengths})
        table = pd.concat([forward, backward], ignore_index=True)
        layer = (walk["layer"].astype(object).where(walk["layer"].notna(), "road").to_numpy()
                 if "layer" in walk.columns else np.full(len(walk), "road", dtype=object))
        table["layer"] = np.concatenate([layer, layer])
        branch = walk["_stop_branch"].to_numpy(dtype=bool) if "_stop_branch" in walk.columns \
            else np.zeros(len(walk), dtype=bool)
        table["kind"] = np.where(np.concatenate([branch, branch]), "connector", "walk")
        table["mode"], table["route_id"] = "walk", pd.NA
        table["time"] = table["length"] / self.walk_speed
        return table

    def build(self, walk_edges: gpd.GeoDataFrame, transit_edges: gpd.GeoDataFrame) -> "MultimodalNetwork":
        """
        Build :attr:`edges` from a walk edge table and a transit edge table.

        Parameters
        ----------
        walk_edges : GeoDataFrame
            Policosm edge table (``u``, ``v``, ``geometry``, optional
            ``foot``) in a projected CRS.  Each row is walkable both ways.
            Its ``layer`` column is kept (e.g. ``virtual`` building branches
            from :func:`~policosm.geoNetworks.add_nodes.add_nodes`); rows
            without a layer are ``road``.
        transit_edges : GeoDataFrame
            Output of :class:`policosm.classes.transportation.Transportation`
            (``transit_edges``) or any table with ``u``, ``v`` (stop ids),
            ``route_id``, ``mode``, ``travel_time`` and geometry; optional
            ``sequence``, ``headway``, ``u_role``, ``v_role``.  Reprojected to
            the walk CRS if needed.

        Returns
        -------
        MultimodalNetwork
            ``self``, for chaining.
        """
        validate_edges(walk_edges, require_projected=True)
        validate_edges(transit_edges)
        if walk_edges.crs is None:
            raise ValueError("walk_edges must have a projected CRS")
        missing = {"route_id", "mode", "travel_time"} - set(transit_edges.columns)
        if missing:
            raise ValueError(f"transit_edges is missing column(s): {sorted(missing)}")
        if transit_edges.crs is not None and transit_edges.crs != walk_edges.crs:
            transit_edges = transit_edges.to_crs(walk_edges.crs)
        _check_ids(walk_edges["u"], walk_edges["v"], transit_edges["u"], transit_edges["v"])

        sort_columns = ["route_id", "sequence"] if "sequence" in transit_edges.columns else ["route_id"]
        transit = transit_edges.sort_values(sort_columns, kind="stable")
        stop_points: dict = {}
        for u, v, geom in zip(transit["u"], transit["v"], transit.geometry):
            stop_points.setdefault(u, geom.coords[0])
            stop_points.setdefault(v, geom.coords[-1])
        walkable = self._link_stops(self._walkable(walk_edges), stop_points)
        walk = self._walk_table(walkable)
        walk_node_ids = set(walk["u"]).union(walk["v"])
        walk_nodes = nodes_from_edges(walkable) if len(walkable) else nodes_from_edges(walk_edges)
        walk_nodes = walk_nodes.loc[walk_nodes.index.isin(walk_node_ids)]
        self._walk_nodes = walk_nodes
        self._walk_tree = cKDTree(np.column_stack([walk_nodes["x"], walk_nodes["y"]])) if len(walk_nodes) else None

        ids = [walkable["u"].to_numpy(), walkable["v"].to_numpy(), transit_edges["u"].to_numpy(),
               transit_edges["v"].to_numpy()]
        all_ids = np.concatenate([np.asarray(a, dtype=np.int64) for a in ids]) if any(len(a) for a in ids) else []
        next_id = int(np.abs(all_ids).max()) + 1 if len(all_ids) else 1

        ride_rows, route_stop_rows = [], []
        has_roles = {"u_role", "v_role"} <= set(transit.columns)
        for route_id, group in transit.groupby("route_id", sort=False):
            previous_v, previous_node = None, None
            for sequence, row in enumerate(group.itertuples(index=False)):
                geom = row.geometry
                start, end = geom.coords[0], geom.coords[-1]
                headway = getattr(row, "headway", np.nan)
                if previous_node is not None and previous_v == row.u:
                    u_node = previous_node
                else:
                    u_node = next_id
                    next_id += 1
                    route_stop_rows.append((u_node, route_id, row.u, sequence, row.mode, headway,
                                            row.u_role if has_roles else "stop", start))
                v_node = next_id
                next_id += 1
                route_stop_rows.append((v_node, route_id, row.v, sequence + 1, row.mode, headway,
                                        row.v_role if has_roles else "stop", end))
                ride_rows.append((u_node, v_node, "ride", row.mode, route_id, float(geom.length),
                                  float(row.travel_time), geom))
                previous_v, previous_node = row.v, v_node

        route_stops = pd.DataFrame(route_stop_rows, columns=["node_id", "route_id", "stop_id", "sequence", "mode",
                                                              "headway", "role", "point"])
        transfer_rows = []
        for node_id, route_id, stop_id, _seq, mode, headway, role, point in route_stop_rows:
            stub = LineString([point, point])
            role = role if isinstance(role, str) else "stop"
            if not role.endswith("exit_only"):
                transfer_rows.append((stop_id, node_id, "board", mode, route_id, 0.0,
                                      self.waiting_time(mode, headway), stub))
            if not role.endswith("entry_only"):
                transfer_rows.append((node_id, stop_id, "alight", mode, route_id, 0.0, 0.0, stub))

        tables = [walk[_COLUMNS]]
        for rows in (ride_rows, transfer_rows):
            if rows:
                tables.append(pd.DataFrame(rows, columns=_COLUMNS))
        edges = pd.concat(tables, ignore_index=True)
        edges["route_id"] = edges["route_id"].astype("Int64")
        layer = edges["kind"].map(KIND_LAYERS)
        layer.iloc[:len(walk)] = walk["layer"].to_numpy()  # walk rows keep their input layer
        edges.insert(edges.columns.get_loc("kind") + 1, "layer", layer)
        self.edges = gpd.GeoDataFrame(edges, geometry="geometry", crs=walk_edges.crs)
        self.route_stops = route_stops.drop(columns=["point", "headway", "role"]).set_index("node_id")
        self._graph = None
        logger.info("multimodal network: %d edges (%s)", len(self.edges),
                    self.edges["kind"].value_counts().to_dict())
        return self

    # -- querying ------------------------------------------------------------

    def _compact(self, rules=None):
        if self.edges is None:
            raise RuntimeError("call build() first")
        if rules is not None:
            from policosm.geoNetworks.layers import layer_weights

            weighted = layer_weights(self.edges, rules, default="time")
            all_nodes = pd.unique(np.concatenate([self.edges["u"].to_numpy(), self.edges["v"].to_numpy()]))
            return build_compact_graph(weighted["u"].to_numpy(), weighted["v"].to_numpy(),
                                       weighted["cost"].to_numpy(dtype=float), directed=True, nodes=all_nodes)
        if self._graph is None:
            self._graph = build_compact_graph(self.edges["u"].to_numpy(), self.edges["v"].to_numpy(),
                                              self.edges["time"].to_numpy(dtype=float), directed=True)
        return self._graph

    def travel_times(self, origins: Iterable, cutoff: float | None = None, backend: str = "auto",
                     include_route_stops: bool = False, rules: dict | None = None) -> pd.Series:
        """
        Fastest travel time (s) from the nearest of *origins* to every reachable node.

        Parameters
        ----------
        origins : iterable of node ids or shapely Points
            Points are linked to their nearest walk node; the straight-line
            walk to it (at ``walk_speed``) is added to the times.  Points
            farther than ``max_connection_distance`` are ignored.
        cutoff : float, optional
            Maximum travel time in seconds.
        backend : {"auto", "scipy", "graph_tool"}
        include_route_stops : bool
            Also return the virtual route-stop nodes.
        rules : dict, optional
            Layer-specific costs (see :func:`policosm.geoNetworks.layers.layer_weights`);
            layers not listed keep their ``time``.  Examples:
            ``{"transit": None}`` walks only, ``{"virtual": lambda r: r.time + 60}``
            adds one minute to every connection and boarding.

        Returns
        -------
        pandas.Series
            Travel times indexed by node id (only reachable nodes), sorted
            by time, named ``time``.
        """
        graph = self._compact(rules)
        if isinstance(origins, (BaseGeometry, int, np.integer)):
            origins = [origins]
        if isinstance(origins, gpd.GeoSeries):
            if origins.crs is not None and origins.crs != self.edges.crs:
                origins = origins.to_crs(self.edges.crs)
            origins = list(origins)
        sources, offsets = [], []
        for origin in origins:
            if isinstance(origin, BaseGeometry):
                if self._walk_tree is None:
                    continue
                distance, position = self._walk_tree.query([origin.x, origin.y], k=1)
                if self.max_connection_distance is not None and distance > self.max_connection_distance:
                    logger.warning("origin %s is %.0f m from the walk network: ignored", origin.wkt, distance)
                    continue
                node = self._walk_nodes.index[position]
                offset = float(distance) / self.walk_speed
            else:
                node, offset = origin, 0.0
            if node not in graph.position:
                raise KeyError(f"origin node {node!r} is not in the multimodal network")
            sources.append(graph.position[node])
            offsets.append(offset)
        if not sources:
            return pd.Series([], dtype=float, name="time", index=pd.Index([], name="node_id"))
        dist = shortest_distances(graph, sources, offsets=offsets, cutoff=cutoff, backend=backend)
        reachable = np.isfinite(dist)
        times = pd.Series(dist[reachable], index=pd.Index(graph.node_ids[reachable], name="node_id"), name="time")
        if not include_route_stops:
            times = times.loc[~times.index.isin(self.route_stops.index)]
        return times.sort_values(kind="stable")
