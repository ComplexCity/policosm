"""
Graphlet (small subgraph) counts per node.

Street networks are sparse and nearly planar: the local arrangement of a
node is well described by a handful of small patterns.  For every node ``v``
of the undirected simple graph (self-loops and parallel edges removed):

==============  ==============================================================
column          definition
==============  ==============================================================
degree          number of distinct neighbours ``d``
triangles       triangles through ``v``
squares         4-cycles through ``v``: ``sum_{u<w in N(v)} |N(u) ∩ N(w) \\ {v}|``
paths2          induced 2-paths centred on ``v``: ``C(d, 2) - triangles``
stars3          induced 3-stars centred on ``v`` (3 pairwise non-adjacent neighbours)
stars4          induced 4-stars centred on ``v`` (4 pairwise non-adjacent neighbours)
==============  ==============================================================

Squares are the numerator of the C4 square clustering used by momepy.  Star
counts enumerate neighbour subsets, costing ``O(sum d^4)``, which is
negligible for street networks (degrees rarely exceed 6).  momepy has no
graphlet module; this follows the orbit-free "cheap" profile suggested for
ORCA-style analyses.
"""

from __future__ import annotations

import itertools
import logging
from math import comb

import geopandas as gpd
import networkx as nx
import pandas as pd

from policosm.geoNetworks.metrics import as_graph

logger = logging.getLogger(__name__)

__all__ = ["graphlet_profile", "square_counts", "induced_star_counts"]


def _simple_undirected(network) -> nx.Graph:
    graph = as_graph(network)
    simple = nx.Graph()
    simple.add_nodes_from(graph.nodes)
    simple.add_edges_from((u, v) for u, v in graph.edges() if u != v)
    return simple


def square_counts(network: gpd.GeoDataFrame | nx.Graph) -> pd.Series:
    """Number of 4-cycles going through each node (Series named ``squares``)."""
    graph = _simple_undirected(network)
    values = {}
    for node in graph.nodes:
        neighbours = list(graph[node])
        total = 0
        for a, b in itertools.combinations(neighbours, 2):
            total += len((set(graph[a]) & set(graph[b])) - {node})
        values[node] = total
    return pd.Series(values, name="squares", dtype=int)


def induced_star_counts(network: gpd.GeoDataFrame | nx.Graph, size: int = 3) -> pd.Series:
    """
    Number of induced stars with *size* leaves centred on each node.

    A leaf set counts when no two leaves are adjacent.
    """
    if size < 2:
        raise ValueError("size must be >= 2")
    graph = _simple_undirected(network)
    values = {}
    for node in graph.nodes:
        neighbours = list(graph[node])
        values[node] = sum(
            1 for subset in itertools.combinations(neighbours, size)
            if not any(graph.has_edge(a, b) for a, b in itertools.combinations(subset, 2))
        )
    return pd.Series(values, name=f"stars{size}", dtype=int)


def graphlet_profile(network: gpd.GeoDataFrame | nx.Graph) -> pd.DataFrame:
    """
    Graphlet counts of every node (see module documentation).

    Returns
    -------
    pandas.DataFrame indexed by node id with columns ``degree``,
    ``triangles``, ``squares``, ``paths2``, ``stars3``, ``stars4``.
    """
    graph = _simple_undirected(network)
    degree = pd.Series(dict(graph.degree()), dtype=int)
    triangles = pd.Series(nx.triangles(graph), dtype=int)
    frame = pd.DataFrame({
        "degree": degree,
        "triangles": triangles,
        "squares": square_counts(graph),
        "paths2": degree.map(lambda d: comb(d, 2)) - triangles,
        "stars3": induced_star_counts(graph, 3),
        "stars4": induced_star_counts(graph, 4),
    })
    frame.index.name = "node_id"
    return frame
