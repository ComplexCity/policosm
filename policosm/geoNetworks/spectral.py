"""
Matrix representations and spectral descriptors of street networks.

==========================  ==================================================
policosm                     equivalent
==========================  ==================================================
adjacency                    networkx.to_scipy_sparse_array
laplacian                    networkx.laplacian_matrix / normalized_laplacian
laplacian_spectrum           networkx.laplacian_spectrum
adjacency_spectrum           networkx.adjacency_spectrum
algebraic_connectivity       networkx.algebraic_connectivity
spectral_gap                 largest minus second largest adjacency eigenvalue
write_adjm / read_adjm       sparse ``.npz`` matrix + CSV node table
==========================  ==================================================

The former graph_tool based implementation is replaced by scipy.sparse, so no
optional dependency is required.  Parallel edges are **summed** (counted when
``weight`` is None), and a self-loop adds its weight once on the diagonal, as
in networkx.
"""

from __future__ import annotations

import logging
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import scipy.sparse as sp
from scipy.sparse import csgraph
from scipy.sparse.linalg import eigsh
from shapely.geometry import LineString

from policosm.geoNetworks.convert import nodes_from_edges, validate_edges

logger = logging.getLogger(__name__)

__all__ = [
    "adjacency",
    "laplacian",
    "laplacian_spectrum",
    "adjacency_spectrum",
    "algebraic_connectivity",
    "spectral_gap",
    "write_adjm",
    "read_adjm",
]

DENSE_LIMIT = 400  # below this many nodes, eigenvalues are computed with dense LAPACK


def adjacency(edges: gpd.GeoDataFrame, directed: bool = False, weight: str | None = None,
              nodelist=None) -> tuple[sp.csr_matrix, np.ndarray]:
    """
    Sparse adjacency matrix of an edge table.

    Parameters
    ----------
    edges : GeoDataFrame
    directed : bool
        Rows are arcs ``u -> v``; otherwise the matrix is symmetric.
    weight : str, optional
        Column summed per node pair (``None`` counts edges, ``"length"``
        falls back to geometry length).
    nodelist : sequence, optional
        Order of rows/columns; nodes absent from the edges become empty rows.
        Edges touching nodes missing from *nodelist* are ignored.

    Returns
    -------
    (matrix, node_ids)
    """
    validate_edges(edges)
    if nodelist is None:
        node_ids = np.unique(np.concatenate([edges["u"].to_numpy(), edges["v"].to_numpy()])) \
            if len(edges) else np.array([], dtype=np.int64)
    else:
        node_ids = np.asarray(list(nodelist))
        if len(set(node_ids.tolist())) != len(node_ids):
            raise ValueError("nodelist contains duplicates")
    position = {n: i for i, n in enumerate(node_ids.tolist())}
    if weight is None:
        data = np.ones(len(edges))
    elif weight == "length" and "length" not in edges.columns:
        data = edges.geometry.length.to_numpy(dtype=float)
    elif weight in edges.columns:
        data = edges[weight].to_numpy(dtype=float)
    else:
        raise KeyError(f"weight column {weight!r} not found in edges")
    rows = np.array([position.get(u, -1) for u in edges["u"].tolist()], dtype=np.int64)
    cols = np.array([position.get(v, -1) for v in edges["v"].tolist()], dtype=np.int64)
    keep = (rows >= 0) & (cols >= 0)
    rows, cols, data = rows[keep], cols[keep], data[keep]
    if not directed:
        off = rows != cols
        rows, cols, data = (np.concatenate([rows, cols[off]]), np.concatenate([cols, rows[off]]),
                            np.concatenate([data, data[off]]))
    n = len(node_ids)
    matrix = sp.coo_matrix((data, (rows, cols)), shape=(n, n)).tocsr()
    matrix.sum_duplicates()
    return matrix, node_ids


def laplacian(edges: gpd.GeoDataFrame, normalized: bool = False, weight: str | None = None,
              nodelist=None) -> tuple[sp.csr_matrix, np.ndarray]:
    """
    Laplacian ``L = D - A`` (or ``I - D^-1/2 A D^-1/2`` when *normalized*) of the
    undirected network.  Isolated nodes have zero rows.
    """
    matrix, node_ids = adjacency(edges, directed=False, weight=weight, nodelist=nodelist)
    matrix = matrix.copy()
    matrix.setdiag(0)  # self-loops do not change the Laplacian
    matrix.eliminate_zeros()
    lap = csgraph.laplacian(matrix.astype(float), normed=normalized)
    return sp.csr_matrix(lap), node_ids


def _eigenvalues(matrix: sp.spmatrix, k: int | None, which: str) -> np.ndarray:
    n = matrix.shape[0]
    if n == 0:
        return np.array([])
    if k is not None and (k < 1 or k > n):
        raise ValueError(f"k must be between 1 and the number of nodes ({n})")
    if k is None or n <= DENSE_LIMIT or k >= n - 1:
        values = np.linalg.eigvalsh(matrix.toarray())
        values = np.sort(values)
        if k is None:
            return values
        return values[:k] if which == "SA" else values[::-1][:k]
    values = eigsh(matrix.astype(float), k=k, which=which, return_eigenvectors=False)
    return np.sort(values) if which == "SA" else np.sort(values)[::-1]


def laplacian_spectrum(edges: gpd.GeoDataFrame, k: int | None = None, normalized: bool = False,
                       weight: str | None = None) -> np.ndarray:
    """
    Laplacian eigenvalues in ascending order (the *k* smallest when given).

    Small networks use dense ``eigvalsh``; large ones the Lanczos solver.
    """
    matrix, _ = laplacian(edges, normalized=normalized, weight=weight)
    return _eigenvalues(matrix, k, "SA")


def adjacency_spectrum(edges: gpd.GeoDataFrame, k: int | None = None, weight: str | None = None) -> np.ndarray:
    """Eigenvalues of the symmetric adjacency matrix in descending order (the *k* largest)."""
    matrix, _ = adjacency(edges, directed=False, weight=weight)
    values = _eigenvalues(matrix, k, "LA")
    return values if k is not None else values[::-1]


def algebraic_connectivity(edges: gpd.GeoDataFrame, normalized: bool = False,
                           weight: str | None = None) -> float:
    """
    Second smallest Laplacian eigenvalue (Fiedler value).

    0 for a disconnected network; ``nan`` with fewer than 2 nodes.
    """
    matrix, _ = laplacian(edges, normalized=normalized, weight=weight)
    if matrix.shape[0] < 2:
        return float("nan")
    n_components, _ = csgraph.connected_components(matrix, directed=False)
    if n_components > 1:
        return 0.0
    values = _eigenvalues(matrix, 2, "SA")
    return float(max(values[1], 0.0))


def spectral_gap(edges: gpd.GeoDataFrame, weight: str | None = None) -> float:
    """Difference between the two largest adjacency eigenvalues (``nan`` below 2 nodes)."""
    matrix, _ = adjacency(edges, directed=False, weight=weight)
    if matrix.shape[0] < 2:
        return float("nan")
    values = _eigenvalues(matrix, 2, "LA")
    return float(values[0] - values[1])


def write_adjm(edges: gpd.GeoDataFrame, matrix_path: str | Path, nodes_path: str | Path,
               directed: bool = False, weight: str | None = None) -> None:
    """
    Save the network as a sparse adjacency matrix and a node table.

    Parameters
    ----------
    edges : GeoDataFrame
    matrix_path : path
        Destination of the ``scipy.sparse.save_npz`` file (``.npz``).
    nodes_path : path
        CSV with ``node_id, x, y`` in matrix order; the CRS is stored in the
        first line as a ``# crs=...`` comment.
    directed : bool
    weight : str, optional
        Column stored as matrix values (edge counts when ``None``).
    """
    matrix, node_ids = adjacency(edges, directed=directed, weight=weight)
    nodes = nodes_from_edges(edges).reindex(node_ids)
    sp.save_npz(matrix_path, matrix)
    table = pd.DataFrame({"node_id": node_ids, "x": nodes["x"].to_numpy(), "y": nodes["y"].to_numpy()})
    crs = edges.crs.to_string() if edges.crs is not None else ""
    with open(nodes_path, "w", encoding="utf-8") as handle:
        handle.write(f"# crs={crs};directed={int(directed)}\n")
        table.to_csv(handle, index=False)


def read_adjm(matrix_path: str | Path, nodes_path: str | Path, weight: str = "weight") -> gpd.GeoDataFrame:
    """
    Read a network written by :func:`write_adjm` back as an edge table.

    Geometries are straight segments between nodes; the matrix value goes to
    the *weight* column.  Undirected files yield one row per node pair.
    """
    matrix = sp.load_npz(matrix_path).tocoo()
    with open(nodes_path, encoding="utf-8") as handle:
        header = handle.readline().strip()
        nodes = pd.read_csv(handle)
    meta = dict(part.split("=", 1) for part in header.lstrip("# ").split(";") if "=" in part)
    crs = meta.get("crs") or None
    directed = meta.get("directed", "0") == "1"
    rows, cols, data = matrix.row, matrix.col, matrix.data
    if not directed:
        keep = rows <= cols
        rows, cols, data = rows[keep], cols[keep], data[keep]
    ids = nodes["node_id"].to_numpy()
    xs, ys = nodes["x"].to_numpy(dtype=float), nodes["y"].to_numpy(dtype=float)
    geometry = [LineString([(xs[a], ys[a]), (xs[b], ys[b])]) for a, b in zip(rows, cols)]
    return gpd.GeoDataFrame({"u": ids[rows], "v": ids[cols], weight: data}, geometry=geometry, crs=crs)
