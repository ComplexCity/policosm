"""
Centrality measures of street networks (primal approach).

Every function accepts a policosm edge table (projected CRS) or a networkx
graph.  Multigraphs are collapsed to the minimum-*weight* simple graph before
any shortest-path computation.  Per-node results are pandas Series indexed by
node id; per-edge results are aligned on the edge table index.

Correspondence with momepy / networkx / UNA
-------------------------------------------
=================================  =========================================
policosm                            equivalent
=================================  =========================================
closeness (radius=None)             momepy.closeness_centrality (global)
closeness (radius=r)                momepy.closeness_centrality(radius, distance)
betweenness(mode="nodes"|"edges")   momepy.betweenness_centrality
straightness                        momepy.straightness_centrality
reach, gravity                      UNA toolbox (Sevtsuk & Mekonnen)
pagerank                            networkx.pagerank
information_centrality              Latora & Marchiori / Porta et al. (MCA)
clustering(kind="square")           momepy.clustering (square clustering)
clustering(kind="triangle")         networkx.clustering
network_extent                      networkx eccentricity/diameter/radius...
connectivity                        networkx node/edge connectivity
multiple_centrality_assessment      Porta, Crucitti & Latora MCA
=================================  =========================================

Deviations from momepy: closeness on directed graphs is computed on
**outgoing** distances (how easily a node reaches the others), whereas
networkx/momepy use incoming distances; local measures use a Dijkstra cut-off
at *radius* which is equivalent to momepy's metric ego graph; straightness
skips node pairs at zero network distance instead of dividing by zero.
"""

from __future__ import annotations

import logging

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd

from policosm.geoNetworks.metrics import as_graph, attach_to_nodes, simple_graph

logger = logging.getLogger(__name__)

__all__ = [
    "closeness",
    "betweenness",
    "straightness",
    "reach",
    "gravity",
    "pagerank",
    "information_centrality",
    "global_efficiency",
    "clustering",
    "network_extent",
    "connectivity",
    "multiple_centrality_assessment",
]

GraphLike = gpd.GeoDataFrame | nx.Graph


def _prepare(network: GraphLike, weight: str | None, directed: bool = False) -> nx.Graph:
    graph = as_graph(network, directed=directed)
    return simple_graph(graph, weight=weight)


def _sssp(graph: nx.Graph, source, weight: str | None, cutoff: float | None = None) -> dict:
    if weight is None:
        return nx.single_source_shortest_path_length(graph, source, cutoff=cutoff)
    return nx.single_source_dijkstra_path_length(graph, source, cutoff=cutoff, weight=weight)


def _xy(graph: nx.Graph, node) -> np.ndarray:
    data = graph.nodes[node]
    if "x" in data and "y" in data:
        return np.array([data["x"], data["y"]], dtype=float)
    if isinstance(node, tuple) and len(node) == 2:
        return np.asarray(node, dtype=float)
    raise ValueError(f"node {node!r} has no x/y coordinates")


def closeness(network: GraphLike, weight: str | None = "length", radius: float | None = None,
              directed: bool = False) -> pd.Series:
    """
    Closeness centrality ``(r-1)/sum(d) * (r-1)/(N-1)`` (Wasserman–Faust).

    ``r`` is the number of reachable nodes (itself included) and ``N`` the
    number of nodes of the whole graph.

    Parameters
    ----------
    network : GeoDataFrame or networkx graph
    weight : str or None
        Edge attribute used as distance; ``None`` counts steps.
    radius : float, optional
        Local closeness: only nodes within *radius* (same unit as *weight*)
        are considered, normalised by the full graph size like momepy.
    directed : bool
        Build a directed graph from the edge table (outgoing distances).

    Returns
    -------
    pandas.Series named ``closeness`` (0 for isolated nodes).
    """
    graph = _prepare(network, weight, directed)
    n_total = graph.number_of_nodes()
    values = {}
    for node in graph.nodes:
        lengths = _sssp(graph, node, weight, cutoff=radius)
        r, total = len(lengths), sum(lengths.values())
        values[node] = (r - 1) / total * (r - 1) / (n_total - 1) if total > 0 and n_total > 1 else 0.0
    return pd.Series(values, name="closeness", dtype=float)


def betweenness(network: GraphLike, weight: str | None = "length", mode: str = "nodes",
                normalized: bool = True, endpoints: bool = False, k: int | None = None,
                seed: int | None = None, radius: float | None = None, directed: bool = False) -> pd.Series:
    """
    Shortest-path betweenness centrality of nodes or edges.

    Parameters
    ----------
    network : GeoDataFrame or networkx graph
    weight : str or None
    mode : {"nodes", "edges"}
        ``edges`` returns one value per row of the edge table (parallel
        edges share the value of the collapsed simple edge).
    normalized, endpoints : bool
        Passed to networkx.
    k : int, optional
        Sample *k* source nodes (approximation for large networks).
    seed : int, optional
        Random seed for the sampling.
    radius : float, optional
        Local betweenness: value of each node inside its own ego graph of
        metric radius *radius* (nodes mode only).
    directed : bool

    Returns
    -------
    pandas.Series named ``betweenness``.
    """
    if mode not in ("nodes", "edges"):
        raise ValueError("mode must be 'nodes' or 'edges'")
    graph = _prepare(network, weight, directed)
    if radius is not None:
        if mode != "nodes":
            raise ValueError("local betweenness is only available for mode='nodes'")
        values = {}
        for node in graph.nodes:
            ego = nx.ego_graph(graph, node, radius=radius, distance=weight)
            values[node] = nx.betweenness_centrality(ego, weight=weight, normalized=normalized,
                                                     endpoints=endpoints)[node]
        return pd.Series(values, name="betweenness", dtype=float)
    if k is not None:
        k = min(k, graph.number_of_nodes())
    if mode == "nodes":
        values = nx.betweenness_centrality(graph, k=k, weight=weight, normalized=normalized,
                                           endpoints=endpoints, seed=seed)
        return pd.Series(values, name="betweenness", dtype=float)
    values = nx.edge_betweenness_centrality(graph, k=k, weight=weight, normalized=normalized, seed=seed)
    if isinstance(network, gpd.GeoDataFrame):
        def lookup(u, v):
            if (u, v) in values:
                return values[(u, v)]
            return values.get((v, u), np.nan) if not graph.is_directed() else np.nan
        data = [lookup(u, v) for u, v in zip(network["u"], network["v"])]
        return pd.Series(data, index=network.index, name="betweenness", dtype=float)
    return pd.Series(values, name="betweenness", dtype=float)


def straightness(network: GraphLike, weight: str | None = "length", normalized: bool = True,
                 radius: float | None = None, directed: bool = False) -> pd.Series:
    """
    Straightness centrality ``mean_j d_euclidean(i, j) / d_network(i, j)``.

    With ``normalized=True`` the mean is taken over the reachable nodes; with
    ``False`` the sum is divided by ``N - 1``.  Pairs at zero network distance
    are skipped.  Nodes need ``x``/``y`` coordinates.

    Returns
    -------
    pandas.Series named ``straightness`` (0 when nothing is reachable).
    """
    graph = _prepare(network, weight, directed)
    n_total = graph.number_of_nodes()
    positions = {node: _xy(graph, node) for node in graph.nodes}
    values = {}
    for node in graph.nodes:
        lengths = _sssp(graph, node, weight, cutoff=radius)
        targets = [(j, d) for j, d in lengths.items() if j != node and d > 0]
        if not targets or n_total < 2:
            values[node] = 0.0
            continue
        origin = positions[node]
        total = sum(np.linalg.norm(origin - positions[j]) / d for j, d in targets)
        values[node] = total / len(targets) if normalized else total / (n_total - 1)
    return pd.Series(values, name="straightness", dtype=float)


def _node_weights(graph: nx.Graph, node_weights) -> dict:
    if node_weights is None:
        return {n: 1.0 for n in graph.nodes}
    if isinstance(node_weights, str):
        return {n: float(d.get(node_weights, 0.0)) for n, d in graph.nodes(data=True)}
    series = pd.Series(node_weights)
    return {n: float(series.get(n, 0.0)) for n in graph.nodes}


def reach(network: GraphLike, radius: float, weight: str | None = "length", node_weights=None,
          include_self: bool = False, directed: bool = False) -> pd.Series:
    """
    Reach centrality: number (or total weight) of nodes within *radius*.

    Parameters
    ----------
    radius : float
        Network distance threshold (unit of *weight*).
    node_weights : str, mapping or Series, optional
        Node attribute name or values indexed by node id (e.g. population,
        number of shops).  Defaults to 1 per node.
    include_self : bool
        Count the node itself.

    Returns
    -------
    pandas.Series named ``reach``.
    """
    if radius is None or radius < 0:
        raise ValueError("radius must be a non-negative number")
    graph = _prepare(network, weight, directed)
    w = _node_weights(graph, node_weights)
    values = {}
    for node in graph.nodes:
        lengths = _sssp(graph, node, weight, cutoff=radius)
        values[node] = sum(w[j] for j in lengths if include_self or j != node)
    return pd.Series(values, name="reach", dtype=float)


def gravity(network: GraphLike, radius: float, beta: float = 0.002, weight: str | None = "length",
            node_weights=None, directed: bool = False) -> pd.Series:
    """
    Gravity index ``sum_{j != i, d <= radius} W_j / exp(beta * d(i, j))``.

    *beta* is expressed per unit of *weight* (0.002 per metre halves the
    attraction every ~350 m).

    Returns
    -------
    pandas.Series named ``gravity``.
    """
    if radius is None or radius < 0:
        raise ValueError("radius must be a non-negative number")
    if beta < 0:
        raise ValueError("beta must be non-negative")
    graph = _prepare(network, weight, directed)
    w = _node_weights(graph, node_weights)
    values = {}
    for node in graph.nodes:
        lengths = _sssp(graph, node, weight, cutoff=radius)
        values[node] = sum(w[j] / np.exp(beta * d) for j, d in lengths.items() if j != node)
    return pd.Series(values, name="gravity", dtype=float)


def pagerank(network: GraphLike, alpha: float = 0.85, weight: str | None = None,
             directed: bool = True) -> pd.Series:
    """
    PageRank of every node (directed by default: rows are arcs ``u -> v``).

    On an undirected street graph PageRank is close to the normalised degree.
    Parallel edges are merged (minimum weight).
    """
    graph = _prepare(network, weight or "length", directed)
    return pd.Series(nx.pagerank(graph, alpha=alpha, weight=weight), name="pagerank", dtype=float)


def global_efficiency(network: GraphLike, weight: str | None = "length") -> float:
    """
    Spatial efficiency ``1 / (N (N - 1)) * sum_{i != j} d_eucl(i, j) / d_net(i, j)``.

    Unreachable pairs contribute 0.  ``nan`` for fewer than 2 nodes.
    """
    graph = _prepare(network, weight)
    return _efficiency(graph, weight, {n: _xy(graph, n) for n in graph.nodes})


def _efficiency(graph: nx.Graph, weight: str | None, positions: dict) -> float:
    n = graph.number_of_nodes()
    if n < 2:
        return float("nan")
    total = 0.0
    for node in graph.nodes:
        origin = positions[node]
        for j, d in _sssp(graph, node, weight).items():
            if j != node and d > 0:
                total += np.linalg.norm(origin - positions[j]) / d
    return total / (n * (n - 1))


def information_centrality(network: GraphLike, weight: str | None = "length") -> pd.Series:
    """
    Information centrality (Latora & Marchiori): relative drop of global
    efficiency when the edges of a node are removed,
    ``(E[G] - E[G_i]) / E[G]``.

    Cost is O(N) all-pairs shortest paths, i.e. roughly O(N³ log N): use it on
    small networks or local extracts only.

    Returns
    -------
    pandas.Series named ``information`` (``nan`` when E[G] is 0).
    """
    graph = _prepare(network, weight)
    positions = {n: _xy(graph, n) for n in graph.nodes}
    base = _efficiency(graph, weight, positions)
    values = {}
    for node in graph.nodes:
        reduced = graph.copy()
        reduced.remove_edges_from(list(reduced.edges(node)))
        eff = _efficiency(reduced, weight, positions)
        values[node] = (base - eff) / base if base and not np.isnan(base) else float("nan")
    return pd.Series(values, name="information", dtype=float)


def clustering(network: GraphLike, kind: str = "square") -> pd.Series:
    """
    Clustering coefficient of every node.

    ``kind="square"`` is the C4 square clustering (Lind et al., used by
    momepy because street grids have few triangles); ``"triangle"`` is the
    usual unweighted triangle clustering.
    """
    if kind not in ("square", "triangle"):
        raise ValueError("kind must be 'square' or 'triangle'")
    graph = _prepare(network, None)
    graph = graph.to_undirected() if graph.is_directed() else graph
    graph = nx.Graph(graph)
    graph.remove_edges_from(nx.selfloop_edges(graph))
    values = nx.square_clustering(graph) if kind == "square" else nx.clustering(graph)
    return pd.Series(values, name=f"{kind}_clustering", dtype=float)


def _largest_component(graph: nx.Graph) -> nx.Graph:
    if graph.number_of_nodes() == 0:
        raise ValueError("the network is empty")
    if graph.is_directed():
        nodes = max(nx.strongly_connected_components(graph), key=len)
    else:
        nodes = max(nx.connected_components(graph), key=len)
    return graph.subgraph(nodes).copy()


def network_extent(network: GraphLike, weight: str | None = "length", directed: bool = False) -> dict:
    """
    Eccentricity based descriptors on the largest (strongly) connected component.

    Returns
    -------
    dict
        ``eccentricity`` (Series), ``diameter``, ``radius``, ``center`` and
        ``periphery`` (lists of node ids) and ``component_size``.
    """
    graph = _largest_component(_prepare(network, weight, directed))
    ecc = nx.eccentricity(graph, weight=weight)
    return {
        "eccentricity": pd.Series(ecc, name="eccentricity", dtype=float),
        "diameter": nx.diameter(graph, e=ecc),
        "radius": nx.radius(graph, e=ecc),
        "center": nx.center(graph, e=ecc),
        "periphery": nx.periphery(graph, e=ecc),
        "component_size": graph.number_of_nodes(),
    }


def connectivity(network: GraphLike) -> dict:
    """
    Global node and edge connectivity (minimum cuts) and average node connectivity.

    These are max-flow based, O(N) flows: reserve them for small networks.
    """
    graph = _prepare(network, None)
    graph = nx.Graph(graph.to_undirected() if graph.is_directed() else graph)
    if graph.number_of_nodes() < 2:
        return {"node_connectivity": 0, "edge_connectivity": 0, "average_node_connectivity": 0.0}
    return {
        "node_connectivity": nx.node_connectivity(graph),
        "edge_connectivity": nx.edge_connectivity(graph),
        "average_node_connectivity": nx.average_node_connectivity(graph),
    }


def multiple_centrality_assessment(edges: gpd.GeoDataFrame, radius: float | None = None,
                                   weight: str | None = "length", information: bool = False,
                                   k: int | None = None, seed: int | None = None) -> gpd.GeoDataFrame:
    """
    Multiple Centrality Assessment (Porta, Crucitti & Latora).

    Computes closeness, betweenness and straightness (and optionally
    information centrality) on the primal metric graph, globally or within a
    metric *radius*, and returns them in a node table.

    Parameters
    ----------
    edges : GeoDataFrame
    radius : float, optional
        Local analysis radius in the unit of *weight*.
    weight : str or None
    information : bool
        Also compute the (expensive) information centrality, global only.
    k, seed : optional
        Betweenness sampling for large networks (global only).

    Returns
    -------
    GeoDataFrame
        Node table with ``closeness``, ``betweenness``, ``straightness`` (and
        ``information``) columns.
    """
    graph = _prepare(edges, weight)
    values = {
        "closeness": closeness(graph, weight=weight, radius=radius),
        "betweenness": betweenness(graph, weight=weight, radius=radius, k=None if radius else k, seed=seed),
        "straightness": straightness(graph, weight=weight, radius=radius),
    }
    if information:
        values["information"] = information_centrality(graph, weight=weight)
    return attach_to_nodes(edges, values)
