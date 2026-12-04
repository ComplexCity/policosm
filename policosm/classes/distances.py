"""
Network distances between arbitrary locations.

:class:`Distances` wraps a policosm edge table into the compact shortest-path
backend (:mod:`policosm._backend`, scipy or graph_tool) and answers distance
queries between points (snapped to their nearest network node) or node ids:
single distances, origin-destination matrices and a callable metric usable by
scikit-learn trees (kernel density estimation on the network).

It replaces the legacy networkx-1 ``Distances`` class which precomputed
all-pairs dictionaries and pickled them.
"""

from __future__ import annotations

import logging
from collections import OrderedDict

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from shapely.geometry import Point

from policosm._backend import shortest_distances
from policosm.geoNetworks.convert import nodes_from_edges, to_compact_graph, validate_edges

logger = logging.getLogger(__name__)

__all__ = ["Distances", "network_metric"]


class Distances:
    """
    Shortest network distances on a street network.

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table in a projected CRS.
    weight : str
        Edge column used as cost (``"length"`` = geometry length, ``"time"``...).
    directed : bool
        Rows are arcs ``u -> v`` (one-way streets).  Distances are then
        asymmetric.
    backend : {"auto", "scipy", "graph_tool"}
    cache_size : int
        Number of single-source distance arrays kept in memory.

    Notes
    -----
    Points are snapped to the nearest **node**; the straight snapping
    distance can be added with ``include_snap=True`` (in CRS units, so only
    meaningful when *weight* is a length).

    Examples
    --------
    >>> d = Distances(edges)
    >>> d.network_distance(Point(0, 0), Point(250, 120))
    >>> d.distance_matrix(schools.geometry, homes.geometry, cutoff=2000)
    """

    def __init__(self, edges: gpd.GeoDataFrame, weight: str = "length", directed: bool = False,
                 backend: str = "auto", cache_size: int = 256):
        validate_edges(edges, require_projected=True)
        if len(edges) == 0:
            raise ValueError("edges is empty")
        self.weight = weight
        self.directed = directed
        self.backend = backend
        self.crs = edges.crs
        self.graph = to_compact_graph(edges, weight=weight, directed=directed)
        nodes = nodes_from_edges(edges)
        self.nodes = nodes.loc[self.graph.node_ids]
        self._tree = cKDTree(self.nodes[["x", "y"]].to_numpy(dtype=float))
        self._cache: OrderedDict = OrderedDict()
        self.cache_size = max(int(cache_size), 1)

    # -- resolution -----------------------------------------------------------
    def nearest_nodes(self, points) -> tuple[np.ndarray, np.ndarray]:
        """
        Nearest network node of every point.

        Parameters
        ----------
        points : iterable of shapely Points or ``(x, y)`` pairs

        Returns
        -------
        (node_ids, snap_distances)
        """
        xy = np.array([(p.x, p.y) if isinstance(p, Point) else (float(p[0]), float(p[1])) for p in points],
                      dtype=float).reshape(-1, 2)
        if len(xy) == 0:
            return np.array([], dtype=self.graph.node_ids.dtype), np.array([])
        dist, idx = self._tree.query(xy)
        return self.graph.node_ids[idx], dist

    def _resolve(self, items) -> tuple[np.ndarray, np.ndarray]:
        """Compact indices and snap distances of points / (x, y) pairs / node ids."""
        indices, snaps = [], []
        for item in items:
            if isinstance(item, Point) or (isinstance(item, (tuple, list, np.ndarray)) and len(item) == 2):
                xy = (item.x, item.y) if isinstance(item, Point) else (float(item[0]), float(item[1]))
                dist, idx = self._tree.query(xy)
                indices.append(int(idx))
                snaps.append(float(dist))
            else:
                key = item.item() if hasattr(item, "item") else item
                if key not in self.graph.position:
                    raise KeyError(f"node {item!r} is not in the network")
                indices.append(self.graph.position[key])
                snaps.append(0.0)
        return np.array(indices, dtype=np.int64), np.array(snaps, dtype=float)

    def _from(self, source: int) -> np.ndarray:
        if source in self._cache:
            self._cache.move_to_end(source)
            return self._cache[source]
        dist = shortest_distances(self.graph, [source], backend=self.backend)
        self._cache[source] = dist
        if len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)
        return dist

    # -- queries ------------------------------------------------------------------
    def network_distance(self, origin, destination, include_snap: bool = False) -> float:
        """
        Shortest network distance between two locations (``inf`` if unreachable).

        *origin* and *destination* are Points, ``(x, y)`` pairs or node ids.
        """
        (a,), (snap_a,) = self._resolve([origin])
        (b,), (snap_b,) = self._resolve([destination])
        value = float(self._from(a)[b])
        return value + snap_a + snap_b if include_snap else value

    def distance_matrix(self, origins, destinations=None, cutoff: float | None = None,
                        include_snap: bool = False) -> pd.DataFrame:
        """
        Origin-destination matrix of network distances.

        Parameters
        ----------
        origins, destinations : iterable of Points, (x, y) pairs or node ids
            Pandas objects keep their index as row/column labels.
            *destinations* defaults to *origins*.
        cutoff : float, optional
            Distances above *cutoff* are reported as ``inf`` (faster searches).
        include_snap : bool
            Add the snapping distances of both ends.

        Returns
        -------
        pandas.DataFrame of shape (len(origins), len(destinations)).
        """
        destinations = origins if destinations is None else destinations
        row_labels = origins.index if isinstance(origins, (pd.Series, pd.Index, gpd.GeoSeries)) \
            else pd.RangeIndex(len(list(origins)))
        col_labels = destinations.index if isinstance(destinations, (pd.Series, pd.Index, gpd.GeoSeries)) \
            else pd.RangeIndex(len(list(destinations)))
        o_idx, o_snap = self._resolve(list(origins))
        d_idx, d_snap = self._resolve(list(destinations))
        matrix = np.full((len(o_idx), len(d_idx)), np.inf)
        for source in np.unique(o_idx):
            if cutoff is None:
                dist = self._from(int(source))
            else:
                dist = shortest_distances(self.graph, [int(source)], cutoff=cutoff, backend=self.backend)
            matrix[o_idx == source] = dist[d_idx]
        if include_snap:
            matrix = matrix + o_snap[:, None] + d_snap[None, :]
            if cutoff is not None:
                matrix[matrix > cutoff] = np.inf
        return pd.DataFrame(matrix, index=row_labels, columns=col_labels)

    def metric(self, include_snap: bool = False, unreachable: float = np.inf):
        """
        Return a ``metric(x, y)`` callable on coordinate pairs.

        Suited for ``sklearn.neighbors.BallTree(X, metric=d.metric())`` with
        ``X`` in the CRS of the network.  Use a large finite *unreachable*
        value (e.g. ``1e12``) for disconnected networks, as trees cannot
        handle ``inf``.  On directed networks the metric is asymmetric, which
        violates the metric assumptions of tree algorithms.
        """
        def _metric(x, y):
            return network_metric(x, y, distances=self, include_snap=include_snap, unreachable=unreachable)
        return _metric


def network_metric(x, y, distances: Distances, include_snap: bool = False,
                   unreachable: float = np.inf) -> float:
    """
    Network distance between coordinate pairs *x* and *y*.

    Signature compatible with scikit-learn user-defined metrics:
    ``BallTree(X, metric=network_metric, distances=d)`` (extra keyword
    arguments are forwarded by sklearn).  Coordinates must be planar in the
    CRS of the network; scikit-learn passes only the coordinate arrays, so
    any configuration goes through keyword arguments.
    """
    value = distances.network_distance((x[0], x[1]), (y[0], y[1]), include_snap=include_snap)
    return unreachable if np.isinf(value) else value
