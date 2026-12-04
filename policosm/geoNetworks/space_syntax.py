"""
Space syntax measures on the dual (segment) graph.

In the dual graph every street segment (row of the edge table) is a node and
two segments are linked when they share an end node.  Each link stores the
deflection ``angle`` between the two segments at the shared node (0° for a
straight continuation, 90° for a right turn), ``angular = angle / 90`` and a
topological ``depth`` of 1.

The functions also accept any networkx graph, e.g. the stroke graph returned
by :func:`policosm.geoNetworks.strokes.coins_to_nx` (an "axial-like" analysis
on continuous streets).

==========================  ==================================================
policosm                     reference
==========================  ==================================================
dual_graph                   momepy.gdf_to_nx(approach="dual", angles=True)
mean_depth                   Hillier & Hanson mean depth
integration                  HH integration ``1 / RRA`` (global or radius-n)
angular_integration          NAIN (Hillier, Yang & Turner 2012)
choice                       topological / angular choice (dual betweenness)
normalized_choice            NACH (Hillier, Yang & Turner 2012)
==========================  ==================================================

Formulas: for a node reaching ``k`` nodes (itself included) with total depth
``TD``: ``MD = TD / (k - 1)``, ``RA = 2 (MD - 1) / (k - 2)``,
``D_k = 2 (k (log2((k + 2) / 3) - 1) + 1) / ((k - 1)(k - 2))``,
``RRA = RA / D_k`` and integration ``= 1 / RRA`` (``inf`` when RA is 0,
``nan`` when ``k < 3``).  ``NAIN = k^1.2 / TD_angular`` and
``NACH = log(choice + 1) / log(TD_angular + 3)``.  momepy does not implement
these measures.
"""

from __future__ import annotations

import logging
from collections import defaultdict

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd

from policosm.geoNetworks.convert import validate_edges

logger = logging.getLogger(__name__)

__all__ = [
    "dual_graph",
    "deflection_angle",
    "mean_depth",
    "integration",
    "angular_integration",
    "choice",
    "normalized_choice",
]


def deflection_angle(a: np.ndarray, b: np.ndarray) -> float:
    """
    Deflection angle in degrees between two segments leaving the same point.

    *a* and *b* are the direction vectors pointing **away** from the shared
    node: opposite vectors (straight line) give 0, perpendicular ones 90.
    """
    norm = np.linalg.norm(a) * np.linalg.norm(b)
    if norm == 0:
        return 0.0
    cosine = np.clip(np.dot(a, b) / norm, -1.0, 1.0)
    return float(180.0 - np.degrees(np.arccos(cosine)))


def _end_vectors(geom, node_is_start: bool) -> np.ndarray:
    coords = np.asarray(geom.coords, dtype=float)[:, :2]
    if node_is_start:
        origin = coords[0]
        others = coords[1:]
    else:
        origin = coords[-1]
        others = coords[-2::-1]
    for point in others:  # skip repeated vertices
        if not np.allclose(point, origin, rtol=0.0, atol=1e-9):
            return point - origin
    return np.zeros(2)


def dual_graph(edges: gpd.GeoDataFrame) -> nx.Graph:
    """
    Build the dual graph of an edge table.

    Nodes are the edge table index labels with ``length``, ``x``, ``y``
    (segment midpoint) attributes; links carry ``angle``, ``angular`` and
    ``depth``.  When two segments share several nodes the smallest deflection
    is kept.
    """
    validate_edges(edges, require_projected=True)
    graph = nx.Graph(crs=edges.crs, approach="dual")
    geoms = edges.geometry.to_numpy()
    midpoints = edges.geometry.interpolate(0.5, normalized=True)
    for label, geom, mid in zip(edges.index, geoms, midpoints):
        graph.add_node(label, length=float(geom.length), x=mid.x, y=mid.y)
    incidences = defaultdict(list)
    for label, u, v, geom in zip(edges.index, edges["u"], edges["v"], geoms):
        incidences[u].append((label, _end_vectors(geom, True)))
        incidences[v].append((label, _end_vectors(geom, False)))
    for items in incidences.values():
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                (a, va), (b, vb) = items[i], items[j]
                if a == b:
                    continue
                angle = deflection_angle(va, vb)
                if graph.has_edge(a, b) and graph[a][b]["angle"] <= angle:
                    continue
                graph.add_edge(a, b, angle=angle, angular=angle / 90.0, depth=1)
    return graph


def _graph(network) -> nx.Graph:
    return network if isinstance(network, nx.Graph) else dual_graph(network)


def _depths(graph: nx.Graph, node, weight: str | None, radius: float | None) -> dict:
    if weight is None:
        return nx.single_source_shortest_path_length(graph, node, cutoff=radius)
    return nx.single_source_dijkstra_path_length(graph, node, cutoff=radius, weight=weight)


def mean_depth(network, radius: float | None = None, weight: str | None = None) -> pd.Series:
    """
    Mean depth ``TD / (k - 1)`` of every node (``nan`` when nothing is reachable).

    Parameters
    ----------
    network : GeoDataFrame (dual graph built) or networkx graph
    radius : float, optional
        Maximum depth (steps, or *weight* units).
    weight : str, optional
        Link attribute (``"angular"`` for angular depth); ``None`` = steps.
    """
    graph = _graph(network)
    values = {}
    for node in graph.nodes:
        depths = _depths(graph, node, weight, radius)
        k = len(depths)
        values[node] = sum(depths.values()) / (k - 1) if k > 1 else float("nan")
    return pd.Series(values, name="mean_depth", dtype=float)


def _d_value(k: int) -> float:
    return 2 * (k * (np.log2((k + 2) / 3) - 1) + 1) / ((k - 1) * (k - 2))


def integration(network, radius: int | None = None) -> pd.Series:
    """
    Topological integration ``1 / RRA`` (Hillier & Hanson), global or radius-n.

    Parameters
    ----------
    network : GeoDataFrame or networkx graph
    radius : int, optional
        Number of steps (``radius=3`` is the classical local integration).

    Returns
    -------
    pandas.Series named ``integration``.
    """
    graph = _graph(network)
    values = {}
    for node in graph.nodes:
        depths = _depths(graph, node, None, radius)
        k = len(depths)
        if k < 3:
            values[node] = float("nan")
            continue
        md = sum(depths.values()) / (k - 1)
        ra = 2 * (md - 1) / (k - 2)
        rra = ra / _d_value(k)
        values[node] = float("inf") if rra == 0 else 1.0 / rra
    return pd.Series(values, name="integration", dtype=float)


def angular_integration(network, radius: float | None = None) -> pd.Series:
    """
    Normalised angular integration NAIN ``k^1.2 / TD_angular``.

    *radius* limits the angular depth (1 = one right angle).  ``nan`` when
    the angular total depth is 0.
    """
    graph = _graph(network)
    values = {}
    for node in graph.nodes:
        depths = _depths(graph, node, "angular", radius)
        total = sum(depths.values())
        values[node] = len(depths) ** 1.2 / total if total > 0 else float("nan")
    return pd.Series(values, name="angular_integration", dtype=float)


def choice(network, angular: bool = False, normalized: bool = False) -> pd.Series:
    """
    Choice: number of shortest (or least-angle) paths through each segment.

    This is the betweenness of the dual graph (endpoints excluded), using
    steps or the ``angular`` link weight.
    """
    graph = _graph(network)
    values = nx.betweenness_centrality(graph, weight="angular" if angular else None,
                                       normalized=normalized, endpoints=False)
    return pd.Series(values, name="angular_choice" if angular else "choice", dtype=float)


def normalized_choice(network) -> pd.Series:
    """Normalised angular choice NACH ``log(CH + 1) / log(TD_angular + 3)``."""
    graph = _graph(network)
    ch = choice(graph, angular=True)
    values = {}
    for node in graph.nodes:
        total = sum(_depths(graph, node, "angular", None).values())
        values[node] = np.log(ch[node] + 1) / np.log(total + 3)
    return pd.Series(values, name="nach", dtype=float)
