"""
Continuity of streets: COINS strokes and stroke-based measures.

COINS (Continuity in Street Networks, Tripathy et al. 2021) splits every
line into 2-point segments and, at every shared point, links each segment to
the neighbour that continues it best (largest interior angle, 180° being a
perfectly straight continuation).  A link is kept when the choice is mutual
and the interior angle is strictly greater than ``angle_threshold``.  Chains
of linked segments are *strokes*: naturally continuous streets that cross
intersections.

==========================  ==================================================
policosm                     momepy equivalent
==========================  ==================================================
COINS                        momepy.COINS
COINS.stroke_gdf             momepy.COINS.stroke_gdf
COINS.stroke_attribute       momepy.COINS.stroke_attribute
coins_to_nx                  momepy.coins_to_nx
stroke_connectivity          momepy.stroke_connectivity
stroke_access                momepy.stroke_access
stroke_orthogonality         momepy.stroke_orthogonality
stroke_spacing               momepy.stroke_spacing
==========================  ==================================================

Deviations from momepy: ``stroke_attribute`` assigns an edge spanning
several strokes to the stroke holding its longest segment (momepy: the last
one processed); ``stroke_spacing`` returns ``nan`` for strokes without
connections instead of raising ``ZeroDivisionError``.
"""

from __future__ import annotations

import itertools
import logging
from collections import defaultdict

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import LineString

logger = logging.getLogger(__name__)

__all__ = [
    "COINS",
    "interior_angle",
    "coins_to_nx",
    "stroke_connectivity",
    "stroke_access",
    "stroke_orthogonality",
    "stroke_spacing",
    "stroke_metrics",
]


def interior_angle(a: np.ndarray, b: np.ndarray) -> float:
    """
    Interior angle in degrees between vectors *a* and *b* leaving the same point.

    180 means the two segments continue each other in a straight line, 0
    that they overlap.  Zero vectors give 0.
    """
    norm = np.linalg.norm(a) * np.linalg.norm(b)
    if norm == 0:
        return 0.0
    cosine = round(float(np.dot(a, b) / norm), 6)
    return float(np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0))))


class COINS:
    """
    Compute continuous strokes of a line network.

    Parameters
    ----------
    edges : GeoDataFrame
        Lines (a policosm edge table or any LineString GeoDataFrame).
        MultiLineStrings must be exploded first.
    angle_threshold : float
        Minimum interior angle (degrees, exclusive) to continue a stroke;
        0 accepts any mutual best continuation.
    flow_mode : bool
        Also link segments at points where exactly two segments meet,
        whatever the angle (keeps a road continuous along sharp bends).
    precision : int
        Decimals used to match coordinates of shared points.

    Examples
    --------
    >>> coins = COINS(edges, angle_threshold=120)
    >>> strokes = coins.stroke_gdf()
    >>> edges["stroke"] = coins.stroke_attribute()
    """

    def __init__(self, edges: gpd.GeoDataFrame, angle_threshold: float = 0.0, flow_mode: bool = False,
                 precision: int = 6):
        if not isinstance(edges, gpd.GeoDataFrame):
            raise TypeError("edges must be a geopandas.GeoDataFrame")
        types = set(edges.geom_type.unique())
        if types - {"LineString"}:
            raise ValueError(f"only LineString geometries are supported, got {sorted(types)}")
        if not 0 <= angle_threshold < 180:
            raise ValueError("angle_threshold must be in [0, 180)")
        self.edges = edges
        self.angle_threshold = float(angle_threshold)
        self.flow_mode = flow_mode
        self.precision = precision
        self._build_segments()
        self._link_segments()
        self._build_strokes()

    # -- construction -------------------------------------------------------
    def _key(self, xy) -> tuple:
        return round(float(xy[0]), self.precision), round(float(xy[1]), self.precision)

    def _build_segments(self) -> None:
        coords, owners = [], []
        for position, geom in enumerate(self.edges.geometry.to_numpy()):
            points = np.asarray(geom.coords, dtype=float)[:, :2]
            for a, b in zip(points[:-1], points[1:]):
                if np.allclose(a, b, rtol=0.0, atol=1e-9):
                    continue  # repeated vertex
                coords.append((a, b))
                owners.append(position)
        self.segment_coords = np.array(coords, dtype=float).reshape(-1, 2, 2)
        self.segment_edge = np.array(owners, dtype=np.int64)
        self.segment_length = np.hypot(*(self.segment_coords[:, 1] - self.segment_coords[:, 0]).T) \
            if len(coords) else np.array([])
        incidences = defaultdict(list)  # point -> [(segment, end)]
        for s, (a, b) in enumerate(self.segment_coords):
            incidences[self._key(a)].append((s, 0))
            incidences[self._key(b)].append((s, 1))
        self.incidences = incidences

    def _vector(self, segment: int, end: int) -> np.ndarray:
        a, b = self.segment_coords[segment]
        return b - a if end == 0 else a - b

    def _link_segments(self) -> None:
        links = {}
        for items in self.incidences.values():
            if len(items) < 2:
                continue
            best = {}
            for i, (s, e) in enumerate(items):
                candidates = [(interior_angle(self._vector(s, e), self._vector(t, f)), j)
                              for j, (t, f) in enumerate(items) if t != s]
                if candidates:
                    angle, j = max(candidates)
                    best[i] = (j, angle)
            for i, (j, angle) in best.items():
                if i < j and best.get(j, (None,))[0] == i:
                    if angle > self.angle_threshold or (self.flow_mode and len(items) == 2):
                        links[items[i]] = items[j]
                        links[items[j]] = items[i]
        self.links = links

    def _walk(self, segment: int, end: int, visited: set) -> list:
        """Follow links from (segment, end); return [(segment, reversed?)] in walking order."""
        chain = []
        current = (segment, end)
        while current in self.links:
            nxt, nxt_end = self.links[current]
            if nxt in visited:
                break
            visited.add(nxt)
            chain.append((nxt, nxt_end == 1))  # entering by its end means walking it backwards
            current = (nxt, 1 - nxt_end)
        return chain

    def _build_strokes(self) -> None:
        stroke_of = np.full(len(self.segment_coords), -1, dtype=np.int64)
        strokes = []
        for s in range(len(self.segment_coords)):
            if stroke_of[s] >= 0:
                continue
            visited = {s}
            forward = self._walk(s, 1, visited)
            backward = self._walk(s, 0, visited)
            ordered = [(t, not rev) for t, rev in reversed(backward)] + [(s, False)] + forward
            for t, _ in ordered:
                stroke_of[t] = len(strokes)
            strokes.append(ordered)
        self.segment_stroke = stroke_of
        self.strokes = strokes

    # -- outputs ------------------------------------------------------------
    def _stroke_line(self, ordered: list) -> LineString:
        points = []
        for t, rev in ordered:
            a, b = self.segment_coords[t]
            pair = (b, a) if rev else (a, b)
            if not points:
                points.append(tuple(pair[0]))
            points.append(tuple(pair[1]))
        return LineString(points)

    def stroke_gdf(self) -> gpd.GeoDataFrame:
        """
        One row per stroke.

        Returns
        -------
        GeoDataFrame indexed by ``stroke_id`` with ``n_segments``, ``length``
        and the merged LineString.
        """
        geoms = [self._stroke_line(ordered) for ordered in self.strokes]
        frame = gpd.GeoDataFrame({"n_segments": [len(o) for o in self.strokes]}, geometry=geoms,
                                 crs=self.edges.crs)
        frame["length"] = shapely.length(frame.geometry.to_numpy())
        frame.index.name = "stroke_id"
        return frame[["n_segments", "length", "geometry"]]

    def stroke_attribute(self) -> pd.Series:
        """Stroke id of every row of the input table (aligned on its index)."""
        values = np.full(len(self.edges), -1, dtype=np.int64)
        best = np.full(len(self.edges), -1.0)
        for s, (edge, stroke, length) in enumerate(zip(self.segment_edge, self.segment_stroke,
                                                       self.segment_length)):
            if length > best[edge]:
                best[edge] = length
                values[edge] = stroke
        return pd.Series(values, index=self.edges.index, name="stroke")


def coins_to_nx(coins: COINS) -> nx.Graph:
    """
    Stroke graph: strokes are nodes (``stroke_length`` attribute) linked when
    they meet at a point.

    Links store ``number_connections`` (meeting points) and ``angles``: for
    each meeting point the smallest angle between the two strokes, folded in
    [0, 90].
    """
    graph = nx.Graph()
    lengths = coins.stroke_gdf()["length"]
    for stroke_id, length in lengths.items():
        graph.add_node(stroke_id, stroke_length=float(length))
    for items in coins.incidences.values():
        by_stroke = defaultdict(list)
        for s, e in items:
            by_stroke[int(coins.segment_stroke[s])].append((s, e))
        for a, b in itertools.combinations(sorted(by_stroke), 2):
            angle = min(
                min(theta, 180.0 - theta)
                for (s, e), (t, f) in itertools.product(by_stroke[a], by_stroke[b])
                for theta in [interior_angle(coins._vector(s, e), coins._vector(t, f))]
            )
            if graph.has_edge(a, b):
                graph[a][b]["number_connections"] += 1
                graph[a][b]["angles"].append(angle)
            else:
                graph.add_edge(a, b, number_connections=1, angles=[angle])
    return graph


def stroke_connectivity(graph: nx.Graph) -> pd.Series:
    """Number of connections (meeting points with other strokes) of every stroke."""
    values = {n: sum(d["number_connections"] for _, _, d in graph.edges(n, data=True)) for n in graph.nodes}
    return pd.Series(values, name="stroke_connectivity", dtype=float)


def stroke_access(graph: nx.Graph) -> pd.Series:
    """Connectivity minus degree: repeated connections with the same strokes."""
    connectivity = stroke_connectivity(graph)
    degree = pd.Series(dict(graph.degree()), dtype=float)
    return (connectivity - degree).rename("stroke_access")


def stroke_orthogonality(graph: nx.Graph) -> pd.Series:
    """``sum(sin(angle)) / connectivity`` (0 for strokes without connections)."""
    connectivity = stroke_connectivity(graph)
    values = {}
    for n in graph.nodes:
        total = sum(np.sin(np.radians(a)) for _, _, d in graph.edges(n, data=True) for a in d["angles"])
        values[n] = total / connectivity[n] if connectivity[n] else 0.0
    return pd.Series(values, name="stroke_orthogonality", dtype=float)


def stroke_spacing(graph: nx.Graph) -> pd.Series:
    """Stroke length divided by its connectivity (``nan`` without connections)."""
    connectivity = stroke_connectivity(graph)
    values = {n: (d["stroke_length"] / connectivity[n] if connectivity[n] else float("nan"))
              for n, d in graph.nodes(data=True)}
    return pd.Series(values, name="stroke_spacing", dtype=float)


def stroke_metrics(coins: COINS) -> gpd.GeoDataFrame:
    """Stroke table with connectivity, access, orthogonality and spacing columns."""
    graph = coins_to_nx(coins)
    frame = coins.stroke_gdf()
    for series in (stroke_connectivity(graph), stroke_access(graph), stroke_orthogonality(graph),
                   stroke_spacing(graph)):
        frame[series.name] = series
    return frame
