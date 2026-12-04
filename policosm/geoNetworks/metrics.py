"""
Structural metrics of street networks.

Global indices (meshedness, gamma, cyclomatic number...), per-node and
per-edge descriptors, OSMnx-style summary statistics and their *local*
variants computed on ego graphs around every node.

Every function accepts a policosm edge table (GeoDataFrame with ``u``, ``v``
and LineString ``geometry`` in a projected CRS) or a networkx graph built with
:func:`policosm.geoNetworks.convert.gdf_to_nx`.  Edge tables are read as
**undirected multigraphs** (parallel edges and self-loops are kept and counted,
like momepy).  Directed tables holding both arcs of two-way streets should be
reduced first, or use ``basic_stats(..., directed=True)``.

Correspondence with momepy / OSMnx
----------------------------------
==============================  ==========================================
policosm                         momepy / OSMnx equivalent
==============================  ==========================================
node_degree                      momepy.node_degree
meshedness                       momepy.meshedness (global)
gamma                            momepy.gamma (global)
cyclomatic                       momepy.cyclomatic (global, ``e - v + p``)
edge_node_ratio                  momepy.edge_node_ratio (global)
mean_node_degree                 momepy.mean_node_degree (global)
proportion                       momepy.proportion (global)
cds_length                       momepy.cds_length (global)
mean_node_dist                   momepy.mean_node_dist
node_density                     momepy.node_density (global)
local_metrics                    momepy.subgraph
circuity / circuity_avg          OSMnx stats.circuity_avg
edge_bearings / orientation_*    OSMnx bearing.orientation_entropy
basic_stats                      OSMnx stats.basic_stats
attach_to_nodes                  momepy.nx_to_gdf (attribute transfer)
==============================  ==========================================

Deviations from momepy (section F guards): ``meshedness`` and ``gamma``
return ``nan`` when ``v < 3`` instead of negative or undefined values;
``edge_node_ratio``/``proportion``/``mean_node_degree`` return ``nan`` on
empty graphs; ``cyclomatic`` uses ``e - v + p`` (``p`` components) so it stays
valid for disconnected networks; ``node_density`` returns ``(0, 0)`` when the
total length is 0, like momepy.
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Iterable

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import shapely

from policosm.geoNetworks.convert import gdf_to_nx, nodes_from_edges, validate_edges

logger = logging.getLogger(__name__)

__all__ = [
    "as_graph",
    "simple_graph",
    "node_degree",
    "meshedness",
    "gamma",
    "cyclomatic",
    "edge_node_ratio",
    "mean_node_degree",
    "proportion",
    "cds_length",
    "mean_node_dist",
    "node_density",
    "circuity",
    "circuity_avg",
    "orientation_entropy",
    "orientation_order",
    "basic_stats",
    "local_metrics",
    "attach_to_nodes",
    "LOCAL_METRICS",
]

GraphLike = gpd.GeoDataFrame | nx.Graph


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def as_graph(network: GraphLike, directed: bool = False, length: str = "length") -> nx.Graph:
    """
    Return a networkx graph for *network*.

    A GeoDataFrame is validated (projected CRS required) and converted with
    :func:`~policosm.geoNetworks.convert.gdf_to_nx` as a multigraph; a
    networkx graph is returned unchanged.
    """
    if isinstance(network, nx.Graph):
        return network
    validate_edges(network, require_projected=True)
    return gdf_to_nx(network, directed=directed, multigraph=True, length=length)


def simple_graph(graph: nx.Graph, weight: str | None = "length") -> nx.Graph:
    """
    Collapse a multigraph to a simple graph keeping the minimum-*weight* parallel edge.

    Simple graphs are returned unchanged.  Node attributes are preserved.
    """
    if not graph.is_multigraph():
        return graph
    simple = nx.DiGraph() if graph.is_directed() else nx.Graph()
    simple.graph.update(graph.graph)
    simple.add_nodes_from(graph.nodes(data=True))
    for u, v, data in graph.edges(data=True):
        value = data.get(weight, 1.0) if weight else 1.0
        if simple.has_edge(u, v):
            current = simple[u][v].get(weight, 1.0) if weight else 1.0
            if value >= current:
                continue
        simple.add_edge(u, v, **data)
    return simple


def _counts(graph: nx.Graph) -> tuple[int, int]:
    return graph.number_of_edges(), graph.number_of_nodes()


def _degrees(graph: nx.Graph) -> dict:
    return dict(graph.degree())


# ---------------------------------------------------------------------------
# global structural indices
# ---------------------------------------------------------------------------

def node_degree(network: GraphLike) -> pd.Series:
    """
    Degree of every node (parallel edges count, a self-loop adds 2).

    Returns
    -------
    pandas.Series indexed by node id, named ``degree``.
    """
    graph = as_graph(network)
    return pd.Series(_degrees(graph), name="degree", dtype=float).astype(int)


def meshedness(network: GraphLike) -> float:
    """
    Meshedness (alpha index) ``(e - v + 1) / (2v - 5)`` of a planar network.

    0 for a tree, 1 for a maximal planar graph.  ``nan`` when ``v < 3``.
    """
    e, v = _counts(as_graph(network))
    return float("nan") if v < 3 else (e - v + 1) / (2 * v - 5)


def gamma(network: GraphLike) -> float:
    """Connectivity index ``e / (3 (v - 2))`` of a planar network; ``nan`` when ``v < 3``."""
    e, v = _counts(as_graph(network))
    return float("nan") if v < 3 else e / (3 * (v - 2))


def cyclomatic(network: GraphLike) -> int:
    """Circuit rank ``e - v + p`` where ``p`` is the number of connected components (0 if empty)."""
    graph = as_graph(network)
    e, v = _counts(graph)
    if v == 0:
        return 0
    undirected = graph.to_undirected(as_view=True) if graph.is_directed() else graph
    return e - v + nx.number_connected_components(undirected)


def edge_node_ratio(network: GraphLike) -> float:
    """Ratio ``e / v``; ``nan`` for an empty network."""
    e, v = _counts(as_graph(network))
    return e / v if v else float("nan")


def mean_node_degree(network: GraphLike) -> float:
    """Mean node degree ``2e / v`` (undirected); ``nan`` for an empty network."""
    graph = as_graph(network)
    degrees = _degrees(graph)
    return float(np.mean(list(degrees.values()))) if degrees else float("nan")


def proportion(network: GraphLike, degrees: Iterable[int] = (1, 3, 4)) -> dict:
    """
    Share of nodes having each degree in *degrees*.

    ``degrees=(1, 3, 4)`` gives the proportion of dead-ends, 3-way and 4-way
    intersections.  Values are ``nan`` for an empty network.

    Returns
    -------
    dict
        ``{degree: proportion}``.
    """
    degrees = list(degrees)
    if not degrees:
        raise ValueError("degrees must contain at least one value")
    graph = as_graph(network)
    counts = Counter(_degrees(graph).values())
    v = graph.number_of_nodes()
    return {k: (counts.get(k, 0) / v if v else float("nan")) for k in degrees}


def _cds_lengths(graph: nx.Graph, degrees: dict, length: str) -> list:
    return [d.get(length, 0.0) for u, v, d in graph.edges(data=True) if degrees[u] == 1 or degrees[v] == 1]


def cds_length(network: GraphLike, mode: str = "sum", length: str = "length") -> float:
    """
    Total (``mode="sum"``) or mean (``"mean"``) length of cul-de-sac edges.

    A cul-de-sac edge has at least one end node of degree 1.  The mean of an
    empty set is ``nan``; its sum is 0.
    """
    if mode not in ("sum", "mean"):
        raise ValueError("mode must be 'sum' or 'mean'")
    graph = as_graph(network, length=length)
    values = _cds_lengths(graph, _degrees(graph), length)
    if mode == "sum":
        return float(sum(values))
    return float(np.mean(values)) if values else float("nan")


def mean_node_dist(network: GraphLike, length: str = "length") -> pd.Series:
    """
    Mean length of the edges incident to each node (``nan`` for isolated nodes).

    Returns
    -------
    pandas.Series indexed by node id, named ``mean_node_dist``.
    """
    graph = as_graph(network, length=length)
    values = {}
    for node in graph.nodes:
        lengths = [d.get(length, 0.0) for _, _, d in graph.edges(node, data=True)]
        values[node] = float(np.mean(lengths)) if lengths else float("nan")
    return pd.Series(values, name="mean_node_dist", dtype=float)


def node_density(network: GraphLike, length: str = "length") -> tuple[float, float]:
    """
    Node density per unit of street length.

    Returns
    -------
    (density, weighted_density)
        ``v / L`` and ``sum(deg(n) - 1) / L`` with ``L`` the total length;
        ``(0.0, 0.0)`` when ``L == 0``.
    """
    graph = as_graph(network, length=length)
    total = graph.size(weight=length)
    if total <= 0:
        return 0.0, 0.0
    degrees = _degrees(graph)
    return graph.number_of_nodes() / total, sum(d - 1 for d in degrees.values()) / total


# ---------------------------------------------------------------------------
# geometry based descriptors
# ---------------------------------------------------------------------------

def _straight_distances(edges: gpd.GeoDataFrame) -> np.ndarray:
    geoms = edges.geometry.to_numpy()
    first, last = shapely.get_point(geoms, 0), shapely.get_point(geoms, -1)
    return shapely.distance(first, last)


def circuity(edges: gpd.GeoDataFrame) -> pd.Series:
    """
    Circuity of every edge: length / straight-line distance between its ends.

    1 for a straight street; ``nan`` for closed loops (zero straight distance).

    Returns
    -------
    pandas.Series aligned on the edge index, named ``circuity``.
    """
    validate_edges(edges, require_projected=True)
    straight = _straight_distances(edges)
    lengths = edges.geometry.length.to_numpy(dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        values = np.where(straight > 0, lengths / np.where(straight > 0, straight, 1.0), np.nan)
    return pd.Series(values, index=edges.index, name="circuity")


def circuity_avg(edges: gpd.GeoDataFrame) -> float:
    """
    Network circuity as a ratio of totals: ``sum(length) / sum(straight distance)``.

    Self-loops add to the numerator only (OSMnx convention).  ``nan`` when
    the denominator is 0.
    """
    validate_edges(edges, require_projected=True)
    denominator = float(_straight_distances(edges).sum())
    if denominator <= 0:
        return float("nan")
    return float(edges.geometry.length.sum()) / denominator


def _bearing_histogram(edges: gpd.GeoDataFrame, num_bins: int, weight: str | None) -> np.ndarray:
    from policosm.geoFunctions.compass_bearing import edge_bearings

    validate_edges(edges, require_projected=True)
    if num_bins < 1:
        raise ValueError("num_bins must be >= 1")
    bearings = np.asarray(edge_bearings(edges), dtype=float)
    weights = np.ones(len(bearings)) if weight is None else (
        edges.geometry.length.to_numpy(dtype=float) if weight == "length" and "length" not in edges.columns
        else edges[weight].to_numpy(dtype=float))
    keep = ~np.isnan(bearings)
    bearings, weights = bearings[keep], weights[keep]
    # undirected streets: count each bearing and its reverse
    bearings = np.concatenate([bearings, (bearings + 180.0) % 360.0])
    weights = np.concatenate([weights, weights])
    # 2 * num_bins thin bins, merged in pairs so that bins are centred on 0, 360/num_bins...
    edges_bins = np.linspace(0, 360, num_bins * 2 + 1)
    counts, _ = np.histogram(bearings, bins=edges_bins, weights=weights)
    counts = np.roll(counts, 1)
    return counts[::2] + counts[1::2]


def orientation_entropy(edges: gpd.GeoDataFrame, num_bins: int = 36, weight: str | None = None) -> float:
    """
    Shannon entropy (natural log) of the street bearings histogram (OSMnx).

    Bearings come from the first and last vertex of each edge; each street is
    counted in both directions.  Bins are centred on north (0°).  A perfect
    grid gives ``ln(4)``; uniformly spread bearings tend to ``ln(num_bins)``.
    ``nan`` when there is no measurable bearing.

    Parameters
    ----------
    edges : GeoDataFrame
    num_bins : int
    weight : str, optional
        Column weighting each edge (``"length"`` for length-weighted).
    """
    counts = _bearing_histogram(edges, num_bins, weight)
    total = counts.sum()
    if total <= 0:
        return float("nan")
    p = counts[counts > 0] / total
    return float(-(p * np.log(p)).sum())


def orientation_order(edges: gpd.GeoDataFrame, num_bins: int = 36, weight: str | None = None) -> float:
    """
    Boeing's orientation order ``1 - ((H - H_g) / (H_max - H_g))**2``.

    0 for uniformly spread bearings (``H_max = ln(num_bins)``), 1 for a
    perfect grid (``H_g = ln(4)``).
    """
    entropy = orientation_entropy(edges, num_bins=num_bins, weight=weight)
    h_max, h_grid = np.log(num_bins), np.log(4)
    if h_max <= h_grid:
        raise ValueError("num_bins must be greater than 4")
    return float(1 - ((entropy - h_grid) / (h_max - h_grid)) ** 2)


# ---------------------------------------------------------------------------
# summary statistics (OSMnx basic_stats)
# ---------------------------------------------------------------------------

def _street_table(edges: gpd.GeoDataFrame, directed: bool) -> gpd.GeoDataFrame:
    """Undirected streets: reciprocal arcs of a directed table are counted once."""
    if not directed or len(edges) == 0:
        return edges
    lengths = np.round(edges.geometry.length.to_numpy(dtype=float), 6)
    a = edges["u"].astype(str).to_numpy()
    b = edges["v"].astype(str).to_numpy()
    lo, hi = np.where(a <= b, a, b), np.where(a <= b, b, a)
    key = pd.DataFrame({"lo": lo, "hi": hi, "len": lengths, "fwd": a <= b})
    # the k-th arc in one direction pairs with the k-th arc in the other direction
    key["rank"] = key.groupby(["lo", "hi", "len", "fwd"]).cumcount()
    keep = ~key.duplicated(["lo", "hi", "len", "rank"])
    return edges[keep.to_numpy()]


def basic_stats(edges: gpd.GeoDataFrame, area: float | None = None, directed: bool = False) -> dict:
    """
    OSMnx-style summary statistics of a street network.

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table in a projected CRS (metres).
    area : float, optional
        Area covered by the network in m²; adds ``*_density_km`` values.
    directed : bool
        The table stores arcs (two-way streets appear as two reciprocal
        rows).  ``m`` and ``edge_length_*`` then count arcs while ``street_*``
        values count each street once, like OSMnx.

    Returns
    -------
    dict
        ``n``, ``m``, ``k_avg``, ``edge_length_total``, ``edge_length_avg``,
        ``streets_per_node_avg``, ``streets_per_node_counts``,
        ``streets_per_node_proportions``, ``intersection_count``,
        ``street_length_total``, ``street_segment_count``,
        ``street_length_avg``, ``circuity_avg``, ``self_loop_proportion`` and,
        with *area*, ``node_density_km``, ``intersection_density_km``,
        ``edge_density_km``, ``street_density_km``.  Averages are ``nan`` on
        an empty network.
    """
    validate_edges(edges, require_projected=True)
    if area is not None and area <= 0:
        raise ValueError("area must be positive")
    lengths = edges.geometry.length.to_numpy(dtype=float)
    streets = _street_table(edges, directed)
    street_graph = gdf_to_nx(streets, multigraph=True, attributes=False)
    n = street_graph.number_of_nodes()
    m = len(edges)
    street_count = dict(street_graph.degree())
    counts = Counter(street_count.values())
    max_k = max(counts) if counts else 0
    streets_per_node_counts = {k: counts.get(k, 0) for k in range(max_k + 1)}
    street_lengths = streets.geometry.length.to_numpy(dtype=float)
    self_loops = int((streets["u"].to_numpy() == streets["v"].to_numpy()).sum())

    def ratio(a, b):
        return a / b if b else float("nan")

    stats = {
        "n": n,
        "m": m,
        "k_avg": ratio(2 * m, n),
        "edge_length_total": float(lengths.sum()),
        "edge_length_avg": ratio(float(lengths.sum()), m),
        "streets_per_node_avg": ratio(sum(street_count.values()), n),
        "streets_per_node_counts": streets_per_node_counts,
        "streets_per_node_proportions": {k: ratio(c, n) for k, c in streets_per_node_counts.items()},
        "intersection_count": sum(1 for c in street_count.values() if c >= 2),
        "street_length_total": float(street_lengths.sum()),
        "street_segment_count": len(streets),
        "street_length_avg": ratio(float(street_lengths.sum()), len(streets)),
        "circuity_avg": circuity_avg(streets) if len(streets) else float("nan"),
        "self_loop_proportion": ratio(self_loops, len(streets)),
    }
    if area is not None:
        km2 = area / 1e6
        stats["node_density_km"] = n / km2
        stats["intersection_density_km"] = stats["intersection_count"] / km2
        stats["edge_density_km"] = stats["edge_length_total"] / km2
        stats["street_density_km"] = stats["street_length_total"] / km2
    return stats


# ---------------------------------------------------------------------------
# local (ego graph) metrics
# ---------------------------------------------------------------------------

def _local_values(sub: nx.Graph, degrees: dict, length: str, wanted: set) -> dict:
    e, v = _counts(sub)
    out = {}
    if "meshedness" in wanted:
        out["meshedness"] = float("nan") if v < 3 else (e - v + 1) / (2 * v - 5)
    if "gamma" in wanted:
        out["gamma"] = float("nan") if v < 3 else e / (3 * (v - 2))
    if "cyclomatic" in wanted:
        out["cyclomatic"] = e - v + 1 if v else 0  # an ego graph is connected
    if "edge_node_ratio" in wanted:
        out["edge_node_ratio"] = e / v if v else float("nan")
    if "mean_node_degree" in wanted:
        out["mean_node_degree"] = float(np.mean([degrees[n] for n in sub])) if v else float("nan")
    if wanted & {"proportion_0", "proportion_3", "proportion_4"}:
        counts = Counter(degrees[n] for n in sub)
        out["proportion_0"] = counts.get(1, 0) / v if v else float("nan")
        out["proportion_3"] = counts.get(3, 0) / v if v else float("nan")
        out["proportion_4"] = counts.get(4, 0) / v if v else float("nan")
    if "cds_length" in wanted:
        out["cds_length"] = float(sum(_cds_lengths(sub, degrees, length)))
    if "node_density" in wanted:
        total = sub.size(weight=length)
        if total > 0:
            out["node_density"] = v / total
            out["node_density_weighted"] = sum(degrees[n] - 1 for n in sub) / total
        else:
            out["node_density"] = out["node_density_weighted"] = 0.0
    return out


LOCAL_METRICS = ("meshedness", "gamma", "cyclomatic", "edge_node_ratio", "mean_node_degree",
                 "proportion", "cds_length", "node_density")


def local_metrics(network: GraphLike, radius: float = 5, distance: str | None = None,
                  metrics: Iterable[str] | None = None, length: str = "length") -> pd.DataFrame:
    """
    Local structural metrics on the ego graph of every node (momepy ``subgraph``).

    The ego graph of a node contains every node within *radius* topological
    steps (``distance=None``) or within *radius* metres of network distance
    (``distance="length"`` or any weight column).  It is built once per node
    and all requested metrics are computed on it.  Degrees used by
    ``mean_node_degree``, ``proportion``, ``cds_length`` and the weighted node
    density are those of the **full** graph, like momepy.

    Parameters
    ----------
    network : GeoDataFrame or networkx graph
    radius : float
    distance : str, optional
        Edge attribute used as metric distance; ``None`` = topological steps.
    metrics : iterable of str, optional
        Subset of :data:`LOCAL_METRICS` (default: all).  ``proportion`` yields
        the ``proportion_0`` (dead-ends, degree 1), ``proportion_3`` and
        ``proportion_4`` columns; ``node_density`` yields ``node_density`` and
        ``node_density_weighted``.
    length : str
        Edge attribute holding lengths.

    Returns
    -------
    pandas.DataFrame indexed by node id.
    """
    if radius is None or radius < 0:
        raise ValueError("radius must be a non-negative number")
    metrics = list(LOCAL_METRICS if metrics is None else metrics)
    unknown = set(metrics) - set(LOCAL_METRICS)
    if unknown:
        raise ValueError(f"unknown metric(s) {sorted(unknown)}; choose from {LOCAL_METRICS}")
    wanted = set(metrics)
    if "proportion" in wanted:
        wanted |= {"proportion_0", "proportion_3", "proportion_4"}
    graph = as_graph(network, length=length)
    undirected = graph.to_undirected(as_view=True) if graph.is_directed() else graph
    degrees = _degrees(undirected)
    rows = {}
    for node in undirected.nodes:
        sub = nx.ego_graph(undirected, node, radius=radius, distance=distance)  # already undirected: no per-node copy
        rows[node] = _local_values(sub, degrees, length, wanted)
    frame = pd.DataFrame.from_dict(rows, orient="index")
    frame.index.name = "node_id"
    return frame


def attach_to_nodes(edges: gpd.GeoDataFrame, values: dict | pd.DataFrame | pd.Series,
                    nodes: gpd.GeoDataFrame | None = None) -> gpd.GeoDataFrame:
    """
    Join per-node results to a node GeoDataFrame.

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table used to build the node table when *nodes* is not given.
    values : Series, DataFrame or dict of Series
        Results indexed by node id (Series names become column names).
    nodes : GeoDataFrame, optional
        Existing node table indexed by node id.

    Returns
    -------
    GeoDataFrame
        Copy of the node table with the new columns.
    """
    nodes = nodes_from_edges(edges) if nodes is None else nodes.copy()
    if isinstance(values, pd.Series):
        values = values.to_frame(values.name or "value")
    elif isinstance(values, dict):
        values = pd.DataFrame(values)
    return nodes.join(values, how="left")
