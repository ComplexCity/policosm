"""
Shortest-path backend shared by every network algorithm of policosm.

policosm stores networks as edge GeoDataFrames (``u``, ``v``, ``geometry`` and
attributes).  Heavy graph computations (Dijkstra with a cut-off, multi-source
reachability, connected components) are run on a compact integer graph built
from that table:

* ``scipy`` (default, always available) uses :mod:`scipy.sparse.csgraph`.
* ``graph_tool`` is used when it is importable and ``backend="graph_tool"`` or
  ``backend="auto"`` is requested.  It is optional because it cannot be
  installed with pip.

Both backends return exactly the same numbers; tests assert it when
graph_tool is installed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp
from scipy.sparse import csgraph

try:  # pragma: no cover - depends on the environment
    import graph_tool as _gt

    if not hasattr(_gt, "Graph"):  # an empty namespace package / stub, not the real library
        raise ImportError("graph_tool stub without compiled extension")
    import graph_tool.topology as _gt_topology

    HAS_GRAPH_TOOL = True
except Exception:  # ImportError, or broken compiled extension
    _gt = None
    _gt_topology = None
    HAS_GRAPH_TOOL = False

BACKENDS = ("auto", "scipy", "graph_tool")


def resolve_backend(backend: str = "auto") -> str:
    """Return the concrete backend name for *backend* (``auto``/``scipy``/``graph_tool``)."""
    if backend not in BACKENDS:
        raise ValueError(f"backend must be one of {BACKENDS}, got {backend!r}")
    if backend == "graph_tool":
        if not HAS_GRAPH_TOOL:
            raise ImportError("graph_tool is not installed; use backend='scipy' or 'auto'")
        return "graph_tool"
    if backend == "auto":
        return "graph_tool" if HAS_GRAPH_TOOL else "scipy"
    return "scipy"


@dataclass
class CompactGraph:
    """
    Integer-indexed weighted graph built from an edge list.

    Attributes
    ----------
    node_ids : numpy.ndarray
        ``node_ids[i]`` is the original node id of compact vertex ``i``.
    position : dict
        Original node id -> compact vertex index.
    matrix : scipy.sparse.csr_matrix
        ``matrix[i, j]`` is the minimum weight among parallel edges i -> j.
        Undirected graphs are stored symmetrically.
    directed : bool
    """

    node_ids: np.ndarray
    position: dict
    matrix: sp.csr_matrix
    directed: bool
    _gt_graph: object = field(default=None, repr=False)

    @property
    def n(self) -> int:
        return len(self.node_ids)

    def index_of(self, nodes) -> np.ndarray:
        """Compact indices of the original *nodes* (raises KeyError for unknown ids)."""
        return np.fromiter((self.position[n] for n in nodes), dtype=np.int64, count=len(nodes))


def build_compact_graph(u, v, weights, directed: bool, nodes=None) -> CompactGraph:
    """
    Build a :class:`CompactGraph` from parallel arrays.

    Parallel edges are reduced to their minimum weight (scipy would otherwise
    sum them).  Explicit zero weights are preserved as edges.  Negative or
    non-finite weights raise ``ValueError``.

    Parameters
    ----------
    u, v : array-like
        Source and target node ids (any hashable, usually OSM integer ids).
    weights : array-like of float
    directed : bool
    nodes : iterable, optional
        Extra node ids to include even if isolated.
    """
    u = np.asarray(u)
    v = np.asarray(v)
    w = np.asarray(weights, dtype=float)
    if not (len(u) == len(v) == len(w)):
        raise ValueError("u, v and weights must have the same length")
    if len(w) and (not np.all(np.isfinite(w)) or np.any(w < 0)):
        raise ValueError("edge weights must be finite and non-negative")

    all_ids = np.concatenate([u, v]) if nodes is None else np.concatenate([u, v, np.asarray(list(nodes))])
    if len(all_ids):
        node_ids, inverse = np.unique(all_ids, return_inverse=True)
    else:
        node_ids, inverse = np.array([], dtype=np.int64), np.array([], dtype=np.int64)
    m = len(u)
    rows, cols = inverse[:m], inverse[m:2 * m]

    if not directed:
        rows, cols = np.concatenate([rows, cols]), np.concatenate([cols, rows])
        w = np.concatenate([w, w])

    n = len(node_ids)
    if len(w):
        # keep the minimum weight per (row, col): sort by weight then keep first occurrence
        order = np.lexsort((w, cols, rows))
        rows, cols, w = rows[order], cols[order], w[order]
        keep = np.ones(len(w), dtype=bool)
        keep[1:] = (rows[1:] != rows[:-1]) | (cols[1:] != cols[:-1])
        rows, cols, w = rows[keep], cols[keep], w[keep]
    matrix = sp.csr_matrix((w, (rows, cols)), shape=(n, n))
    position = {nid.item() if hasattr(nid, "item") else nid: i for i, nid in enumerate(node_ids)}
    return CompactGraph(node_ids=node_ids, position=position, matrix=matrix, directed=directed)


def _with_virtual_source(graph: CompactGraph, sources: np.ndarray, offsets: np.ndarray) -> sp.csr_matrix:
    """Return the matrix extended with a virtual vertex ``n`` linked to *sources* by *offsets*."""
    n = graph.n
    coo = graph.matrix.tocoo()
    rows = np.concatenate([coo.row, np.full(len(sources), n)])
    cols = np.concatenate([coo.col, sources])
    data = np.concatenate([coo.data, offsets])
    # several offsets for the same source: keep the minimum
    order = np.lexsort((data, cols, rows))
    rows, cols, data = rows[order], cols[order], data[order]
    keep = np.ones(len(data), dtype=bool)
    keep[1:] = (rows[1:] != rows[:-1]) | (cols[1:] != cols[:-1])
    return sp.csr_matrix((data[keep], (rows[keep], cols[keep])), shape=(n + 1, n + 1))


def shortest_distances(graph: CompactGraph, sources, offsets=None, cutoff: float | None = None,
                       backend: str = "auto", return_predecessors: bool = False):
    """
    Multi-source shortest distances from compact vertex indices *sources*.

    Each source ``s`` starts with an initial distance ``offsets[s]`` (default
    0), so the result is ``min_s(offset_s + d(s, x))`` for every vertex x.
    Vertices farther than *cutoff* get ``inf``.

    Returns
    -------
    dist : numpy.ndarray of shape (n,)
    pred : numpy.ndarray of shape (n,), only if *return_predecessors*.
        Predecessor compact index on the shortest path tree, ``-1`` for
        sources and unreachable vertices.
    """
    sources = np.atleast_1d(np.asarray(sources, dtype=np.int64))
    if offsets is None:
        offsets = np.zeros(len(sources))
    offsets = np.atleast_1d(np.asarray(offsets, dtype=float))
    if len(offsets) != len(sources):
        raise ValueError("offsets must have the same length as sources")
    n = graph.n
    if n == 0 or len(sources) == 0:
        dist = np.full(n, np.inf)
        return (dist, np.full(n, -1)) if return_predecessors else dist
    limit = np.inf if cutoff is None else float(cutoff)

    engine = resolve_backend(backend)
    if engine == "graph_tool":  # pragma: no cover - exercised only where graph_tool exists
        dist, pred = _gt_shortest_distances(graph, sources, offsets, limit)
    else:
        matrix = _with_virtual_source(graph, sources, offsets)
        dist, pred = csgraph.dijkstra(matrix, directed=True, indices=n, limit=limit,
                                      return_predecessors=True)
        dist, pred = dist[:n], pred[:n]
        pred = np.where(pred == n, -1, pred)
        pred = np.where(pred < 0, -1, pred)
    dist = np.where(dist > limit, np.inf, dist)
    if return_predecessors:
        pred = np.where(np.isinf(dist), -1, pred)
        return dist, pred
    return dist


def _gt_shortest_distances(graph: CompactGraph, sources, offsets, limit):  # pragma: no cover
    n = graph.n
    g = _gt.Graph(directed=True)
    g.add_vertex(n + 1)
    coo = graph.matrix.tocoo()
    rows = np.concatenate([coo.row, np.full(len(sources), n)])
    cols = np.concatenate([coo.col, sources])
    data = np.concatenate([coo.data, offsets])
    weight = g.new_edge_property("double")
    g.add_edge_list(np.column_stack([rows, cols, data]), eprops=[weight])
    max_dist = None if np.isinf(limit) else limit
    dist, pred = _gt_topology.shortest_distance(g, source=g.vertex(n), weights=weight, max_dist=max_dist,
                                                pred_map=True)
    d = np.array(dist.a[:n], dtype=float)
    d[d > 1e300] = np.inf
    p = np.array(pred.a[:n], dtype=np.int64)
    p = np.where((p == n) | (p == np.arange(n)), -1, p)
    return d, p


def _gt_graph(graph: CompactGraph):  # pragma: no cover - exercised only where graph_tool exists
    """graph-tool copy of the compact graph (built once and cached), with its ``weight`` edge property."""
    if graph._gt_graph is None:
        g = _gt.Graph(directed=True)
        g.add_vertex(graph.n)
        coo = graph.matrix.tocoo()
        weight = g.new_edge_property("double")
        g.add_edge_list(np.column_stack([coo.row, coo.col, coo.data]), eprops=[weight])
        g.ep["weight"] = weight
        graph._gt_graph = g
    return graph._gt_graph


def reversed_graph(graph: CompactGraph) -> CompactGraph:
    """The same graph with every arc reversed (distances *to* a vertex become distances *from* it)."""
    if not graph.directed:
        return graph
    return CompactGraph(node_ids=graph.node_ids, position=graph.position, matrix=graph.matrix.T.tocsr(),
                        directed=True)


def distance_rows(graph: CompactGraph, sources, limit: float = np.inf, backend: str = "auto") -> np.ndarray:
    """
    Distances from each of *sources* (compact indices) to every vertex: an array ``(len(sources), n)``.

    Vertices farther than *limit* get ``inf``. With graph-tool each search stops at *limit*; scipy also stops
    there but its cost grows with the whole graph, so keep graphs local (tiles) for very large networks.
    """
    sources = np.atleast_1d(np.asarray(sources, dtype=np.int64))
    if graph.n == 0 or len(sources) == 0:
        return np.full((len(sources), graph.n), np.inf)
    if resolve_backend(backend) == "graph_tool":  # pragma: no cover - exercised only where graph_tool exists
        g = _gt_graph(graph)
        weight = g.ep["weight"]
        max_dist = None if np.isinf(limit) else float(limit)
        rows = np.empty((len(sources), graph.n))
        for i, s in enumerate(sources):
            rows[i] = _gt_topology.shortest_distance(g, source=g.vertex(int(s)), weights=weight,
                                                     max_dist=max_dist).a
    else:
        rows = np.atleast_2d(csgraph.dijkstra(graph.matrix, directed=True, indices=sources,
                                              limit=limit if np.isfinite(limit) else np.inf))
    rows[rows > limit] = np.inf
    return rows


def connected_components(graph: CompactGraph, strong: bool = False):
    """Return ``(n_components, labels)``; weak components unless *strong* is True on a directed graph."""
    connection = "strong" if (strong and graph.directed) else "weak"
    return csgraph.connected_components(graph.matrix, directed=graph.directed, connection=connection)
