"""
Public transport extraction from OpenStreetMap route relations.

Created in June 2018 in ComplexCity Lab, rewritten in 2026.
@author: github.com/fpfaende

The legacy implementation guessed the direction of each line from the names
of its terminus stations.  OSM *Public Transport v2* (PTv2) route relations
already encode everything needed:

* one relation per direction (``type=route``, ``route=bus|tram|...``),
* member ways listed in travel order (each way may be drawn in either
  direction),
* stop members (``role=stop``, ``stop_entry_only``, ``stop_exit_only``) and
  platform members (``role=platform*``) listed in travel order,
* ``route_master`` relations grouping the directions of one line.

:class:`Transportation` reads a ``.osm``/``.pbf`` file in two passes with
pyosmium (relations first, then only the ways and nodes they reference) and
produces three tables:

``routes``
    one row per route relation with its ordered geometry.
``stops``
    one row per (route, stop) with the stop sequence and the distance of the
    stop along the route.
``transit_edges``
    a policosm edge table (``u``, ``v``, ``geometry``) linking consecutive
    stops of every route with the sub-line travelled between them and a
    ``travel_time`` in seconds.

Stops are identified by their OSM node id.  When a stop is only mapped as a
platform *way* (or area), its id is the **negated** way id so that it cannot
collide with a node id.
"""

from __future__ import annotations

import logging
import re

import geopandas as gpd
import numpy as np
import osmium
import pandas as pd
import shapely
from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import substring

logger = logging.getLogger(__name__)

__all__ = [
    "ROUTE_MODES",
    "DEFAULT_SPEEDS_KMH",
    "STOP_ROLES",
    "PLATFORM_ROLES",
    "Transportation",
    "parse_interval",
    "chain_ways",
    "transit_edges_from_routes",
]

ROUTE_MODES = ("bus", "trolleybus", "tram", "light_rail", "subway", "train", "monorail", "ferry", "funicular")

#: average commercial speeds (stops included) in km/h
DEFAULT_SPEEDS_KMH = {
    "bus": 20.0,
    "trolleybus": 20.0,
    "tram": 25.0,
    "light_rail": 30.0,
    "subway": 30.0,
    "train": 60.0,
    "monorail": 30.0,
    "ferry": 15.0,
    "funicular": 10.0,
}

STOP_ROLES = ("stop", "stop_entry_only", "stop_exit_only")
PLATFORM_ROLES = ("platform", "platform_entry_only", "platform_exit_only")
_ROUTE_TAGS = ("ref", "name", "from", "to", "operator", "network", "colour")

_INTERVAL_RE = re.compile(r"^\s*(\d+)(?::(\d{1,2}))?(?::(\d{1,2}))?\s*$")


def parse_interval(value) -> float:
    """
    Parse an OSM ``interval``/``headway`` tag into seconds.

    Accepted formats are ``"MM"``, ``"HH:MM"`` and ``"HH:MM:SS"``.  Anything
    else (``None``, ``"10-15"``, ``"Mo-Fr 10"``...) returns ``nan``.

    Examples
    --------
    >>> parse_interval("15"), parse_interval("01:30"), parse_interval("00:05:30")
    (900.0, 5400.0, 330.0)
    """
    if value is None:
        return np.nan
    match = _INTERVAL_RE.match(str(value))
    if match is None:
        return np.nan
    a, b, c = match.groups()
    if b is None:
        return float(int(a) * 60)
    if c is None:
        return float(int(a) * 3600 + int(b) * 60)
    return float(int(a) * 3600 + int(b) * 60 + int(c))


# ---------------------------------------------------------------------------
# osmium handlers (internal)
# ---------------------------------------------------------------------------

class _RelationCollector(osmium.SimpleHandler):
    """Pass 1: keep route and route_master relations and their members."""

    def __init__(self, modes):
        super().__init__()
        self.modes = set(modes)
        self.routes: dict[int, dict] = {}
        self.masters: dict[int, dict] = {}

    def relation(self, r):
        relation_type = r.tags.get("type")
        if relation_type == "route" and r.tags.get("route") in self.modes:
            self.routes[r.id] = {
                "tags": {t.k: t.v for t in r.tags},
                "members": [(m.type, m.ref, m.role) for m in r.members],
            }
        elif relation_type == "route_master" and r.tags.get("route_master") in self.modes:
            self.masters[r.id] = {
                "tags": {t.k: t.v for t in r.tags},
                "members": [m.ref for m in r.members if m.type == "r"],
            }


class _ElementCollector(osmium.SimpleHandler):
    """Pass 2 (with locations): keep the referenced nodes and ways."""

    def __init__(self, node_ids, way_ids):
        super().__init__()
        self.node_ids = node_ids
        self.way_ids = way_ids
        self.nodes: dict[int, dict] = {}
        self.ways: dict[int, dict] = {}

    def node(self, n):
        if n.id in self.node_ids and n.location.valid():
            self.nodes[n.id] = {"lon": n.location.lon, "lat": n.location.lat, "name": n.tags.get("name")}

    def way(self, w):
        if w.id not in self.way_ids:
            return
        refs, coords = [], []
        for nd in w.nodes:
            if nd.location.valid():
                refs.append(nd.ref)
                coords.append((nd.location.lon, nd.location.lat))
        if len(coords) == 0:
            return
        self.ways[w.id] = {"refs": refs, "coords": coords, "name": w.tags.get("name")}


# ---------------------------------------------------------------------------
# geometry helpers
# ---------------------------------------------------------------------------

def _orient_first(first: dict, second: dict | None) -> tuple[list, list]:
    """Orient the first way of a chain so that it ends where the second way starts or ends."""
    refs, coords = list(first["refs"]), list(first["coords"])
    if second is None or refs[0] == refs[-1]:
        return refs, coords
    second_refs = second["refs"]
    second_closed = len(second_refs) > 2 and second_refs[0] == second_refs[-1]
    ends = set(second_refs) if second_closed else {second_refs[0], second_refs[-1]}
    if refs[-1] not in ends and refs[0] in ends:
        refs.reverse()
        coords.reverse()
    return refs, coords


def _walk_ring(refs: list, coords: list, entry: int, exits: set) -> tuple[list, list]:
    """Follow a closed way (roundabout) from node *entry* in drawing order until a node in *exits*."""
    ring_refs, ring_coords = refs[:-1], coords[:-1]
    start = ring_refs.index(entry)
    order = list(range(start, len(ring_refs))) + list(range(0, start + 1))
    out_refs, out_coords = [], []
    for k, i in enumerate(order):
        out_refs.append(ring_refs[i])
        out_coords.append(ring_coords[i])
        if k > 0 and ring_refs[i] in exits:
            break
    return out_refs, out_coords


def chain_ways(ways: list[dict]) -> list[tuple[list, list]]:
    """
    Chain ordered route ways into continuous node sequences.

    Each way is a dict with ``refs`` (node ids) and ``coords`` (x, y).  Ways
    are oriented so that each one continues the previous one, whichever
    direction it was drawn in.  Closed ways (roundabouts) are followed in
    their drawing direction from the entry node to the node where the next
    way leaves.  When two consecutive ways do not touch, a new part starts.

    Returns
    -------
    list of (refs, coords)
        One element per continuous part; a part has at least one coordinate.
    """
    parts: list[tuple[list, list]] = []
    refs: list = []
    coords: list = []
    for i, way in enumerate(ways):
        nxt = ways[i + 1] if i + 1 < len(ways) else None
        w_refs, w_coords = list(way["refs"]), list(way["coords"])
        closed = len(w_refs) > 2 and w_refs[0] == w_refs[-1]
        if not refs:
            refs, coords = _orient_first(way, nxt)
            continue
        end = refs[-1]
        if closed and end in w_refs:
            exits = {nxt["refs"][0], nxt["refs"][-1]} if nxt is not None else set()
            r, c = _walk_ring(w_refs, w_coords, end, exits)
            refs += r[1:]
            coords += c[1:]
        elif w_refs[0] == end:
            refs += w_refs[1:]
            coords += w_coords[1:]
        elif w_refs[-1] == end:
            refs += w_refs[::-1][1:]
            coords += w_coords[::-1][1:]
        else:
            parts.append((refs, coords))
            refs, coords = _orient_first(way, nxt)
    if refs:
        parts.append((refs, coords))
    return parts


def _parts_to_geometry(parts: list[tuple[list, list]]):
    lines = [LineString(c) for _, c in parts if len(c) >= 2]
    if not lines:
        return None
    if len(lines) == 1:
        return lines[0]
    return MultiLineString(lines)


def _measure_line(geometry) -> LineString:
    """Single LineString used to measure distances along a (possibly multi-part) route."""
    if geometry.geom_type == "LineString":
        return geometry
    coords = []
    for part in geometry.geoms:
        coords.extend(part.coords)
    return LineString(coords)


def _speed_m_s(mode: str, speeds: dict) -> float:
    kmh = speeds.get(mode, speeds.get("default", DEFAULT_SPEEDS_KMH["bus"]))
    if kmh is None or kmh <= 0:
        raise ValueError(f"speed for mode {mode!r} must be positive, got {kmh!r}")
    return kmh / 3.6


def transit_edges_from_routes(routes: gpd.GeoDataFrame, stops: gpd.GeoDataFrame,
                              speeds: dict | None = None) -> gpd.GeoDataFrame:
    """
    Link consecutive stops of every route into a policosm edge table.

    Parameters
    ----------
    routes : GeoDataFrame
        Indexed by ``route_id`` with ``mode``, ``ref``, ``name``, ``headway``
        and a line geometry in a metric CRS.
    stops : GeoDataFrame
        Columns ``route_id``, ``sequence``, ``stop_id``, ``role``, ``distance_along``.
    speeds : dict, optional
        Commercial speed in km/h per mode (defaults to
        :data:`DEFAULT_SPEEDS_KMH`).

    Returns
    -------
    GeoDataFrame
        ``u``, ``v`` (stop ids), ``route_id``, ``sequence`` (index of the
        departure stop), ``mode``, ``ref``, ``name``, ``u_role``, ``v_role``,
        ``headway``, ``length`` (m), ``travel_time`` (s) and the sub-line
        geometry.
    """
    speeds = {**DEFAULT_SPEEDS_KMH, **(speeds or {})}
    columns = ["u", "v", "route_id", "sequence", "mode", "ref", "name", "u_role", "v_role", "headway",
               "length", "travel_time", "geometry"]
    rows = []
    for route_id, group in stops.sort_values(["route_id", "sequence"]).groupby("route_id", sort=False):
        if route_id not in routes.index:
            continue
        route = routes.loc[route_id]
        line = _measure_line(route.geometry)
        speed = _speed_m_s(route["mode"], speeds)
        records = group[["stop_id", "role", "distance_along", "geometry"]].to_numpy()
        for k in range(len(records) - 1):
            (u, u_role, d0, p0), (v, v_role, d1, p1) = records[k], records[k + 1]
            if u == v:
                continue
            if d1 > d0:
                geom = substring(line, d0, d1)
                if geom.geom_type != "LineString" or geom.length == 0:
                    geom = LineString([p0, p1])
            else:
                geom = LineString([p0, p1])
            length = float(geom.length)
            rows.append([u, v, route_id, k, route["mode"], route.get("ref"), route.get("name"), u_role, v_role,
                         route.get("headway", np.nan), length, length / speed, geom])
    table = pd.DataFrame(rows, columns=columns)
    table.insert(len(columns) - 1, "layer", "transit")  # see policosm.geoNetworks.layers
    return gpd.GeoDataFrame(table, geometry="geometry", crs=routes.crs)


# ---------------------------------------------------------------------------
# main class
# ---------------------------------------------------------------------------

class Transportation:
    """
    Extract public transport routes, stops and a transit edge table from OSM.

    Parameters
    ----------
    modes : sequence of str
        ``route=*`` values to keep (default :data:`ROUTE_MODES`).
    speeds : dict, optional
        Commercial speed in km/h per mode, overriding
        :data:`DEFAULT_SPEEDS_KMH`.

    Attributes
    ----------
    routes, stops, transit_edges : GeoDataFrame
        Filled by :meth:`process` (``None`` before).
    projection : int
        EPSG code of the output tables.

    Examples
    --------
    >>> transport = Transportation(modes=("bus", "tram"))
    >>> transport.apply_file("city.osm.pbf").process()  # doctest: +SKIP
    >>> transport.transit_edges.travel_time.sum()  # doctest: +SKIP
    """

    def __init__(self, modes=ROUTE_MODES, speeds: dict | None = None):
        unknown = set(modes) - set(ROUTE_MODES)
        if unknown:
            raise ValueError(f"unknown public transport mode(s) {sorted(unknown)}; choose among {ROUTE_MODES}")
        self.modes = tuple(modes)
        self.speeds = {**DEFAULT_SPEEDS_KMH, **(speeds or {})}
        self.relations: dict[int, dict] = {}
        self.masters: dict[int, dict] = {}
        self.nodes: dict[int, dict] = {}
        self.ways: dict[int, dict] = {}
        self.routes: gpd.GeoDataFrame | None = None
        self.stops: gpd.GeoDataFrame | None = None
        self.transit_edges: gpd.GeoDataFrame | None = None
        self.projection = 4326

    # -- reading -------------------------------------------------------------

    def apply_file(self, filename: str) -> "Transportation":
        """Read *filename* (``.osm``, ``.osm.pbf``, ``.osm.bz2``...) in two passes."""
        relations = _RelationCollector(self.modes)
        relations.apply_file(str(filename))
        self.relations, self.masters = relations.routes, relations.masters

        node_ids, way_ids = set(), set()
        for relation in self.relations.values():
            for member_type, ref, _role in relation["members"]:
                if member_type == "n":
                    node_ids.add(ref)
                elif member_type == "w":
                    way_ids.add(ref)
        elements = _ElementCollector(node_ids, way_ids)
        elements.apply_file(str(filename), locations=True)
        self.nodes, self.ways = elements.nodes, elements.ways
        logger.info("read %d routes, %d route masters, %d nodes and %d ways", len(self.relations),
                    len(self.masters), len(self.nodes), len(self.ways))
        return self

    # -- processing ----------------------------------------------------------

    def _master_of(self) -> dict:
        master_of = {}
        for master_id, master in self.masters.items():
            for route_id in master["members"]:
                master_of[route_id] = master_id
        return master_of

    def _route_records(self):
        master_of = self._master_of()
        route_rows, stop_rows = [], []
        for route_id, relation in self.relations.items():
            tags = relation["tags"]
            master_id = master_of.get(route_id)
            master_tags = self.masters[master_id]["tags"] if master_id is not None else {}
            route_ways, stop_members, platform_members = [], [], []
            for member_type, ref, role in relation["members"]:
                if role in PLATFORM_ROLES:
                    platform_members.append((member_type, ref, role))
                elif role in STOP_ROLES or (member_type == "n" and role in ("", "forward", "backward")):
                    if member_type == "n":
                        stop_members.append((member_type, ref, role or "stop"))
                elif member_type == "w":
                    if ref in self.ways:
                        route_ways.append(self.ways[ref])
                    else:
                        logger.debug("route %s: way %s not in the extract", route_id, ref)

            stops = self._locate(stop_members) or self._locate(platform_members)
            geometry = _parts_to_geometry(chain_ways(route_ways)) if route_ways else None
            source = "ways"
            if geometry is None and len(stops) >= 2:
                geometry, source = LineString([s[3] for s in stops]), "stops"
            if geometry is None:
                logger.warning("route %s (%s) skipped: no located way nor at least two stops", route_id,
                               tags.get("name"))
                continue

            row = {"route_id": route_id, "route_master_id": master_id, "mode": tags.get("route")}
            for key in _ROUTE_TAGS:
                row[key] = tags.get(key, master_tags.get(key))
            interval = tags.get("interval", tags.get("headway", master_tags.get("interval")))
            row["headway"] = parse_interval(interval)
            row["geometry_source"] = source
            row["geometry"] = geometry
            route_rows.append(row)
            for sequence, (stop_id, role, name, point) in enumerate(stops):
                stop_rows.append({"route_id": route_id, "sequence": sequence, "stop_id": stop_id, "role": role,
                                  "name": name, "geometry": Point(point)})
        return route_rows, stop_rows

    def _locate(self, members) -> list:
        """Return ``[(stop_id, role, name, (lon, lat))]`` for the located members."""
        located = []
        for member_type, ref, role in members:
            if member_type == "n" and ref in self.nodes:
                node = self.nodes[ref]
                located.append((ref, role, node["name"], (node["lon"], node["lat"])))
            elif member_type == "w" and ref in self.ways:
                way = self.ways[ref]
                coords = way["coords"]
                if len(coords) >= 4 and coords[0] == coords[-1]:
                    centre = shapely.Polygon(coords).centroid
                elif len(coords) >= 2:
                    centre = LineString(coords).centroid
                else:
                    centre = Point(coords[0])
                located.append((-ref, role, way["name"], (centre.x, centre.y)))
        return located

    def process(self, project_to_meters: bool = True, epsg: int | None = None) -> "Transportation":
        """
        Build :attr:`routes`, :attr:`stops` and :attr:`transit_edges`.

        Parameters
        ----------
        project_to_meters : bool
            Project the tables to a metric CRS (required for lengths and
            travel times).  If ``False`` the tables stay in EPSG:4326 and
            ``transit_edges`` is not computed.
        epsg : int, optional
            Target EPSG code; by default the most accurate local metric
            projection is chosen with
            :func:`policosm.utils.projections.get_most_accurate_epsg`.
        """
        route_rows, stop_rows = self._route_records()
        route_columns = ["route_id", "route_master_id", "mode", *_ROUTE_TAGS, "headway", "geometry_source",
                         "geometry"]
        routes = gpd.GeoDataFrame(pd.DataFrame(route_rows, columns=route_columns), geometry="geometry",
                                  crs=4326).set_index("route_id")
        stops = gpd.GeoDataFrame(
            pd.DataFrame(stop_rows, columns=["route_id", "sequence", "stop_id", "role", "name", "geometry"]),
            geometry="geometry", crs=4326)
        self.projection = 4326
        if project_to_meters and len(routes):
            if epsg is None:
                from policosm.utils.projections import get_most_accurate_epsg

                centre = routes.geometry.union_all().centroid
                epsg = int(get_most_accurate_epsg((centre.x, centre.y)))
            routes = routes.to_crs(epsg=epsg)
            stops = stops.to_crs(epsg=epsg)
            self.projection = epsg

        stops["distance_along"] = self._distances_along(routes, stops)
        routes["length"] = routes.geometry.length if self.projection != 4326 else np.nan
        self.routes, self.stops = routes, stops
        if self.projection != 4326:
            self.transit_edges = transit_edges_from_routes(routes, stops, self.speeds)
        else:
            self.transit_edges = None
        logger.info("processed %d routes, %d stops", len(routes), len(stops))
        return self

    @staticmethod
    def _distances_along(routes: gpd.GeoDataFrame, stops: gpd.GeoDataFrame) -> np.ndarray:
        """Monotonic distance of each stop along its route (loops visit stops in order)."""
        distances = np.zeros(len(stops))
        positions = {route_id: np.flatnonzero(stops["route_id"].to_numpy() == route_id)
                     for route_id in stops["route_id"].unique()}
        geoms = stops.geometry.to_numpy()
        for route_id, idx in positions.items():
            line = _measure_line(routes.loc[route_id].geometry)
            previous = 0.0
            for i in idx[np.argsort(stops["sequence"].to_numpy()[idx], kind="stable")]:
                remaining = substring(line, previous, line.length) if previous < line.length else None
                if remaining is None or remaining.length == 0 or remaining.geom_type != "LineString":
                    distances[i] = previous
                    continue
                previous = previous + remaining.project(geoms[i])
                distances[i] = previous
        return distances

    # -- convenience ---------------------------------------------------------

    def route_masters(self) -> pd.DataFrame:
        """Return the route_master relations: ``route_master_id``, ``mode``, ``ref``, ``name``, ``n_routes``."""
        rows = [{"route_master_id": master_id, "mode": master["tags"].get("route_master"),
                 "ref": master["tags"].get("ref"), "name": master["tags"].get("name"),
                 "n_routes": len(master["members"])} for master_id, master in self.masters.items()]
        return pd.DataFrame(rows, columns=["route_master_id", "mode", "ref", "name", "n_routes"]).set_index(
            "route_master_id")

    def physical_stops(self) -> gpd.GeoDataFrame:
        """One row per distinct stop id with its name, location and the number of routes serving it."""
        if self.stops is None:
            raise RuntimeError("call process() first")
        grouped = self.stops.groupby("stop_id")
        table = pd.DataFrame({"name": grouped["name"].first(), "n_routes": grouped["route_id"].nunique()})
        geometry = grouped.geometry.first()
        return gpd.GeoDataFrame(table, geometry=geometry.to_numpy(), crs=self.stops.crs)
