"""
Concentric measures around places, and stochastic null models: is a 15-minute city made by the streets or by
where things are?

The concentric (or *hierarchical*) measurements of complex networks describe a node by what lies in the successive
rings around it: ring *h* holds the nodes *h* steps away (Costa & Sporns 2005, cortical networks; Costa, Tognetti &
Silva 2008; Silva et al. 2016, "concentric network symmetry", tested on street networks). This module adapts them to
places on street networks:

* :func:`ring_profiles` counts, for every origin, the street nodes, the street length and the places of every
  category in rings of travel time (e.g. 0-3, 3-6, ... 12-15 minutes on foot). Rings of time rather than of steps,
  because the number of steps on a street graph mostly reflects how streets are split into segments.
* :func:`concentric_measures` gives the topological measures of the literature in rings of steps: ring size,
  concentric degree (edges from ring h to ring h+1), convergence ratio, and the *accessibility* and *symmetry* of a
  walk moving outward ring by ring (backbone version of Silva et al. 2016: edges inside a ring are ignored).
* Two null models separate the urban fabric from the network:

  - the **urban null** (:func:`shuffle_places`, :func:`urban_null_counts`) keeps the streets and moves every
    facility to a random building of the same area (same commune, same grid cell...): if a building's count of
    facilities is no different from the shuffled ones, where facilities sit explains nothing beyond density;
  - the **network null** (:func:`planar_null`) keeps every place and replaces the streets by a random planar network
    on the same intersections with the same total length (a minimum spanning tree plus random Delaunay edges): if
    the counts are no different, the street layout explains nothing beyond where intersections are.

  :func:`z_scores` compares the observed counts with the null runs.

References: Costa & Sporns, Eur. Phys. J. B 48:567 (2005), doi:10.1140/epjb/e2006-00017-1; Costa, Tognetti &
Silva, Physica A 387:6201 (2008), arXiv:0710.1857; Travençolo & Costa, Phys. Lett. A 373:89 (2008); Silva et al.,
Information Sciences 333:61 (2016), doi:10.1016/j.ins.2015.11.014; Bruno, Monteiro Melo, Campanelli & Loreto,
Nature Cities 1:633 (2024), doi:10.1038/s44284-024-00119-4 (stochastic redistribution of services).
"""

from __future__ import annotations

import logging
from typing import Sequence

import geopandas as gpd
import numpy as np
import pandas as pd
import scipy.sparse as sp
from scipy.sparse import csgraph
from scipy.spatial import Delaunay
from shapely import linestrings

from policosm._backend import distance_rows
from policosm.geoNetworks.convert import to_compact_graph, validate_edges

logger = logging.getLogger(__name__)

__all__ = ["ring_profiles", "concentric_measures", "shuffle_places", "urban_null_counts", "planar_null",
           "z_scores", "RINGS"]

#: Default ring limits in seconds: 3-minute rings up to 15 minutes.
RINGS = (180.0, 360.0, 540.0, 720.0, 900.0)


def _series(values, name="node_id") -> pd.Series:
    return values if isinstance(values, pd.Series) else pd.Series(list(values), name=name)


def ring_profiles(edges: gpd.GeoDataFrame, origins, places=None, categories=None,
                  rings: Sequence[float] = RINGS, weight: str | None = "time", directed: bool = False,
                  network: bool = True, backend: str = "auto", batch_size: int = 64) -> pd.DataFrame:
    """
    What lies in each ring of travel time around every origin.

    Ring *k* holds what is reached in more than ``rings[k-1]`` and at most ``rings[k]`` (the first ring starts at
    0, the origin's own node included).

    Parameters
    ----------
    edges : GeoDataFrame
        Network with the *weight* column, origins and places linked to it
        (:func:`~policosm.geoNetworks.proximity.link_places`).
    origins : sequence or Series of node ids
        One per origin (NaN: not linked, NaN row). The result keeps its index.
    places : sequence or Series of node ids, optional
        Facilities, buildings, inhabitants... (NaN ignored); counted per *categories* (default one ``places``
        column).
    rings : sequence of float
        Increasing upper limits of the rings, in the unit of *weight*.
    network : bool
        Also count street nodes (``nodes``) and street length (``length``, metres, edges whose two ends are in the
        ring or closer).
    directed : bool
        Rows are arcs: times go from the origin outward.

    Returns
    -------
    DataFrame
        Indexed like *origins*, columns ``(measure, ring limit)``; measures ``nodes``, ``length`` and one per
        category.
    """
    validate_edges(edges)
    limits = np.asarray(sorted(float(r) for r in rings))
    if not len(limits) or limits[0] < 0:
        raise ValueError("rings must be non-negative increasing limits")
    origins = _series(origins)
    graph = to_compact_graph(edges, weight=weight, directed=directed)
    unknown = [n for n in pd.unique(origins.dropna().to_numpy()) if n not in graph.position]

    # what every node holds: places per category
    holdings, names = np.zeros((graph.n, 0)), []
    if places is not None:
        places = _series(places)
        cats = (pd.Series("places", index=places.index) if categories is None
                else pd.Series(np.asarray(list(categories), dtype=object), index=places.index))
        if len(cats) != len(places):
            raise ValueError("categories must have one value per place")
        linked = places.notna()
        unknown += [n for n in pd.unique(places[linked].to_numpy()) if n not in graph.position]
        names = sorted(pd.unique(cats[linked].astype(str)))
        holdings = np.zeros((graph.n, len(names)))
        if linked.any():
            column = cats[linked].astype(str).map({n: i for i, n in enumerate(names)}).to_numpy()
            np.add.at(holdings, (graph.index_of(places[linked].to_numpy()), column), 1.0)
    if unknown:
        raise KeyError(f"unknown node(s): {unknown[:5]}")
    measures = (["nodes", "length"] if network else []) + names
    if not measures:
        raise ValueError("nothing to count: give places or network=True")

    if network:
        coo = graph.matrix.tocoo()
        edge_rows, edge_cols = coo.row, coo.col
        lengths = to_compact_graph(edges, weight="length", directed=directed).matrix.tocoo()
        # same sparsity pattern (same u, v): align on (row, col)
        length_lookup = sp.csr_matrix((lengths.data, (lengths.row, lengths.col)), shape=graph.matrix.shape)
        edge_length = np.asarray(length_lookup[edge_rows, edge_cols]).ravel()
        if not directed:
            once = edge_rows < edge_cols
            edge_rows, edge_cols, edge_length = edge_rows[once], edge_cols[once], edge_length[once]

    has_node = origins.notna().to_numpy()
    unique_nodes = pd.unique(origins[has_node].to_numpy())
    sources = graph.index_of(unique_nodes) if len(unique_nodes) else np.array([], dtype=np.int64)
    per_source = np.zeros((len(sources), len(measures), len(limits)))
    step = max(1, int(batch_size))
    for start in range(0, len(sources), step):
        rows = distance_rows(graph, sources[start:start + step], limit=limits[-1], backend=backend)
        ring = np.searchsorted(limits, rows, side="left")  # 0..len-1 inside, len(limits) beyond (inf)
        for k in range(len(limits)):
            inside = (ring == k).astype(float)
            values = []
            if network:
                values.append(inside.sum(axis=1))
                # an edge belongs to the ring of its farther end
                far = np.maximum(ring[:, edge_rows], ring[:, edge_cols])
                values.append(((far == k) * edge_length).sum(axis=1))
            if names:
                values.extend((inside @ holdings).T)
            per_source[start:start + step, :, k] = np.column_stack(values)
    columns = pd.MultiIndex.from_product([measures, limits], names=["measure", "ring"])
    result = pd.DataFrame(np.nan, index=origins.index, columns=columns)
    if len(sources):
        lookup = pd.Series(np.arange(len(sources)), index=unique_nodes)
        result.loc[has_node, :] = per_source[lookup.loc[origins[has_node].to_numpy()].to_numpy()].reshape(
            has_node.sum(), -1)
    return result


def concentric_measures(edges: gpd.GeoDataFrame, origins, max_order: int = 5, directed: bool = False) -> pd.DataFrame:
    """
    Topological concentric measures in rings of steps (Costa et al.), for every origin node.

    For every order h = 1..max_order:

    * ``size``: nodes exactly h steps away;
    * ``degree``: edges from ring h-1 to ring h (concentric degree of ring h-1);
    * ``convergence``: ``degree / size``, the edges arriving per node of the ring (above 1: the ring is reached by
      several paths);
    * ``accessibility``: ``exp(entropy)`` of where a walker ends after h steps when it moves outward only, choosing
      uniformly among the neighbours of the next ring (edges inside a ring ignored: "backbone" version of
      Silva et al. 2016), the effective number of ring nodes it reaches;
    * ``symmetry``: ``accessibility / size`` in (0, 1]; 1 when every node of the ring is reached evenly.

    Parameters
    ----------
    edges : GeoDataFrame
    origins : sequence of node ids
    max_order : int
    directed : bool

    Returns
    -------
    DataFrame
        Indexed by origin, columns ``(measure, h)``.
    """
    validate_edges(edges)
    if max_order < 1:
        raise ValueError("max_order must be at least 1")
    origins = _series(origins)
    graph = to_compact_graph(edges, weight=None, directed=directed)
    adjacency = graph.matrix.copy()
    adjacency.data[:] = 1.0
    adjacency.setdiag(0)
    adjacency.eliminate_zeros()
    adjacency = adjacency.tocsr()
    measures = ["size", "degree", "convergence", "accessibility", "symmetry"]
    orders = np.arange(1, max_order + 1)
    out = np.full((len(origins), len(measures), max_order), np.nan)
    for row, origin in enumerate(origins.to_numpy()):
        if pd.isna(origin):
            continue
        if origin not in graph.position:
            raise KeyError(f"unknown node: {origin}")
        source = graph.position[origin]
        levels = csgraph.dijkstra(adjacency, directed=True, indices=source, limit=max_order + 0.5)
        steps = np.where(np.isfinite(levels), levels, -1).astype(int)
        probability = np.zeros(graph.n)
        probability[source] = 1.0
        for h in orders:
            previous, ring = np.flatnonzero(steps == h - 1), np.flatnonzero(steps == h)
            if not len(ring):
                out[row, :, h - 1] = [0, 0, np.nan, 0, np.nan]
                probability = np.zeros(graph.n)
                continue
            outward = adjacency[previous][:, ring]  # edges ring h-1 -> ring h
            degree = outward.sum()
            out_degree = np.asarray(outward.sum(axis=1)).ravel()
            weights = np.divide(probability[previous], out_degree, out=np.zeros(len(previous)),
                                where=out_degree > 0)
            arriving = outward.T @ weights
            probability = np.zeros(graph.n)
            total = arriving.sum()
            if total > 0:
                probability[ring] = arriving / total  # walkers stuck at a dead end are dropped
                p = probability[ring][probability[ring] > 0]
                accessibility = float(np.exp(-(p * np.log(p)).sum()))
            else:
                accessibility = 0.0
            out[row, :, h - 1] = [len(ring), degree, degree / len(ring), accessibility, accessibility / len(ring)]
    columns = pd.MultiIndex.from_product([measures, orders], names=["measure", "h"])
    return pd.DataFrame(out.reshape(len(origins), -1), index=origins.index, columns=columns)


def shuffle_places(places, candidates, groups=None, candidate_groups=None, categories=None,
                   seed=None) -> pd.Series:
    """
    Urban null model: move every place to a random candidate location of the same group.

    Parameters
    ----------
    places : Series of node ids
        Where the facilities are (NaN kept NaN).
    candidates : Series of node ids
        Where a facility could be (usually the nodes of every building).
    groups, candidate_groups : sequence, optional
        Group of every place and of every candidate, in the same order (commune code, grid cell...); a place only
        moves within its group, and stays put when its group has no candidate. Default: one group.
    categories : Series, optional
        Not used to choose the location (the category travels with the facility); accepted for symmetry with
        :func:`urban_null_counts`.
    seed : int or numpy Generator

    Returns
    -------
    Series
        New node of every place, indexed like *places*.
    """
    rng = np.random.default_rng(seed)
    places, candidates = _series(places), _series(candidates)
    groups = pd.Series(0, index=places.index) if groups is None else pd.Series(np.asarray(groups), index=places.index)
    candidate_groups = (pd.Series(0, index=candidates.index) if candidate_groups is None
                        else pd.Series(np.asarray(candidate_groups), index=candidates.index))
    linked = candidates.notna()
    candidates, candidate_groups = candidates[linked], candidate_groups[linked]
    if not len(candidates):
        raise ValueError("no candidate location")
    pool = {g: c.to_numpy() for g, c in candidates.groupby(candidate_groups.to_numpy())}
    result = pd.Series(np.nan, index=places.index, dtype=object)
    for group, members in places[places.notna()].groupby(groups[places.notna()].to_numpy()):
        choices = pool.get(group)
        if choices is None or not len(choices):
            result.loc[members.index] = members.to_numpy()  # nowhere to move: stays put
            continue
        result.loc[members.index] = rng.choice(choices, size=len(members), replace=True)
    return result.infer_objects().rename(places.name)


def urban_null_counts(edges: gpd.GeoDataFrame, origins, places, categories, candidates, runs: int = 20,
                      groups=None, candidate_groups=None, threshold: float = 900.0, weight: str | None = "time",
                      directed: bool = False, seed=None, backend: str = "auto", batch_size: int = 64):
    """
    Facility counts with facilities shuffled among candidate locations, *runs* times (urban null model).

    Returns ``(mean, std)`` DataFrames shaped like :func:`~policosm.geoNetworks.proximity.facility_counts`.
    """
    from policosm.geoNetworks.proximity import facility_counts

    if runs < 2:
        raise ValueError("runs must be at least 2")
    rng = np.random.default_rng(seed)
    total = squares = None
    for run in range(runs):
        moved = shuffle_places(places, candidates, groups=groups, candidate_groups=candidate_groups, seed=rng)
        counts = facility_counts(edges, origins, moved, categories, threshold=threshold, weight=weight,
                                 directed=directed, backend=backend, batch_size=batch_size)
        total = counts if total is None else total + counts
        squares = counts ** 2 if squares is None else squares + counts ** 2
        logger.info("urban null: run %d / %d", run + 1, runs)
    mean = total / runs
    std = np.sqrt(np.maximum(squares / runs - mean ** 2, 0.0) * runs / (runs - 1))
    return mean, std


def planar_null(edges: gpd.GeoDataFrame, seed=None, length_ratio: float = 1.0, attributes: dict | None = None
                ) -> gpd.GeoDataFrame:
    """
    Network null model: a random planar street network on the same intersections, with the same total length.

    The nodes are the ends of *edges*. The null network is their Euclidean minimum spanning tree (so it is connected)
    plus Delaunay edges drawn at random until the total length reaches ``length_ratio`` times the length of *edges*
    (straight lines, no crossing). Run it on the bare streets, then link the places
    (:func:`~policosm.geoNetworks.proximity.link_places`).

    Parameters
    ----------
    edges : GeoDataFrame
        Streets (projected CRS).
    seed : int or numpy Generator
    length_ratio : float
        Target total length relative to the streets'.
    attributes : dict, optional
        Columns given to every null edge; default ``highway="residential"``, ``foot``/``bicycle``/``motorcar``
        allowed, ``one_way=False``, ``level=3`` (residential).

    Returns
    -------
    GeoDataFrame
        Columns ``u``, ``v``, ``length``, the attributes and LineString ``geometry``.
    """
    validate_edges(edges, require_projected=True)
    rng = np.random.default_rng(seed)
    starts = edges.geometry.apply(lambda g: g.coords[0])
    ends = edges.geometry.apply(lambda g: g.coords[-1])
    coords = pd.concat([pd.Series(list(starts), index=edges["u"].to_numpy()),
                        pd.Series(list(ends), index=edges["v"].to_numpy())])
    coords = coords[~coords.index.duplicated()]
    ids = coords.index.to_numpy()
    xy = np.array(coords.tolist(), dtype=float)
    if len(xy) < 3:
        raise ValueError("at least three nodes are needed")
    target = float(edges.geometry.length.sum()) * length_ratio

    triangles = Delaunay(xy).simplices
    pairs = np.sort(np.vstack([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [0, 2]]]), axis=1)
    pairs = np.unique(pairs, axis=0)
    lengths = np.hypot(*(xy[pairs[:, 0]] - xy[pairs[:, 1]]).T)
    keep = lengths > 0
    pairs, lengths = pairs[keep], lengths[keep]
    # minimum spanning tree of the Delaunay graph = Euclidean minimum spanning tree
    matrix = sp.csr_matrix((lengths, (pairs[:, 0], pairs[:, 1])), shape=(len(xy), len(xy)))
    tree = csgraph.minimum_spanning_tree(matrix).tocoo()
    in_tree = set(zip(np.minimum(tree.row, tree.col), np.maximum(tree.row, tree.col)))
    chosen = np.array([(a, b) in in_tree for a, b in pairs])
    total = lengths[chosen].sum()
    for i in rng.permutation(np.flatnonzero(~chosen)):
        if total >= target:
            break
        chosen[i] = True
        total += lengths[i]
    pairs, lengths = pairs[chosen], lengths[chosen]
    columns = {"highway": "residential", "foot": True, "bicycle": True, "motorcar": True, "one_way": False,
               "level": 3}
    columns.update(attributes or {})
    table = {"u": ids[pairs[:, 0]], "v": ids[pairs[:, 1]], "length": lengths}
    table.update({k: [v] * len(pairs) for k, v in columns.items()})
    geometry = linestrings(np.stack([xy[pairs[:, 0]], xy[pairs[:, 1]]], axis=1))
    return gpd.GeoDataFrame(table, geometry=geometry, crs=edges.crs)


def z_scores(observed: pd.DataFrame, mean: pd.DataFrame, std: pd.DataFrame) -> pd.DataFrame:
    """``(observed - mean) / std``; 0 where both the difference and the spread are 0, NaN where only the spread is."""
    difference = observed - mean
    z = difference / std.where(std > 0)
    return z.mask((std == 0) & (difference == 0), 0.0)
