"""
Cleaning of edge tables: invalid rows, self-loops, duplicates and components.

Created in February 2017 in ComplexCity Lab, rewritten in 2026.
@author: github.com/fpfaende
"""

from __future__ import annotations

import logging

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from policosm._backend import connected_components
from policosm.geoNetworks.convert import to_compact_graph, validate_edges

logger = logging.getLogger(__name__)

__all__ = [
    "remove_invalid",
    "remove_self_loops",
    "remove_duplicates",
    "component_labels",
    "largest_component",
    "clean_network",
]


def remove_invalid(edges: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    Drop rows without ``u``/``v`` ids or with a missing, empty or invalid geometry.

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table.

    Returns
    -------
    GeoDataFrame
        A filtered copy.
    """
    validate_edges(edges)
    geoms = edges.geometry
    array = geoms.to_numpy()
    keep = edges["u"].notna() & edges["v"].notna()
    keep &= ~shapely.is_missing(array) & ~shapely.is_empty(array)
    keep &= shapely.get_num_coordinates(array) >= 2
    removed = int((~keep).sum())
    if removed:
        logger.debug("removed %d invalid edges", removed)
    return edges.loc[keep].copy()


def remove_self_loops(edges: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Drop the edges whose ``u`` equals ``v``; returns a copy."""
    validate_edges(edges)
    return edges.loc[edges["u"] != edges["v"]].copy()


def _pair_keys(edges: gpd.GeoDataFrame, directed: bool) -> pd.Series:
    u = edges["u"].astype(str)
    v = edges["v"].astype(str)
    if directed:
        return u + "\x00" + v
    low = np.where(u <= v, u, v)
    high = np.where(u <= v, v, u)
    return pd.Series(low, index=edges.index) + "\x00" + pd.Series(high, index=edges.index)


def remove_duplicates(edges: gpd.GeoDataFrame, directed: bool = False, geometry: bool = True) -> gpd.GeoDataFrame:
    """
    Drop duplicated edges, keeping the first occurrence.

    Parameters
    ----------
    edges : GeoDataFrame
    directed : bool
        If False, ``u -> v`` and ``v -> u`` are the same pair.
    geometry : bool
        If True (default) two edges are duplicates only when their geometries
        are also identical (orientation ignored when undirected).  If False,
        only the shortest edge of every node pair is kept.

    Returns
    -------
    GeoDataFrame
    """
    validate_edges(edges)
    if len(edges) == 0:
        return edges.copy()
    keys = _pair_keys(edges, directed)
    if geometry:
        geoms = edges.geometry.to_numpy()
        if not directed:
            geoms = shapely.normalize(geoms)
        keys = keys + "\x00" + pd.Series(shapely.to_wkb(geoms, hex=True), index=edges.index)
        keep = ~keys.duplicated(keep="first")
        return edges.loc[keep].copy()
    order = edges.geometry.length.to_numpy().argsort(kind="stable")
    sorted_keys = keys.iloc[order]
    first = sorted_keys[~sorted_keys.duplicated(keep="first")].index
    return edges.loc[edges.index.isin(first)].copy()


def component_labels(edges: gpd.GeoDataFrame, directed: bool = False, strong: bool = False) -> pd.Series:
    """
    Connected component label of every node.

    Parameters
    ----------
    edges : GeoDataFrame
    directed : bool
        Treat rows as arcs ``u -> v``.
    strong : bool
        Strongly connected components (only meaningful when *directed*).

    Returns
    -------
    pandas.Series
        Indexed by node id; labels are integers sorted so that ``0`` is the
        largest component.
    """
    validate_edges(edges)
    if len(edges) == 0:
        return pd.Series([], dtype=int, name="component")
    graph = to_compact_graph(edges, weight=None, directed=directed)
    _, labels = connected_components(graph, strong=strong)
    sizes = np.bincount(labels)
    rank = np.empty_like(sizes)
    rank[np.argsort(-sizes, kind="stable")] = np.arange(len(sizes))
    return pd.Series(rank[labels], index=pd.Index(graph.node_ids, name="node_id"), name="component")


def largest_component(edges: gpd.GeoDataFrame, directed: bool = False, strong: bool = False) -> gpd.GeoDataFrame:
    """
    Keep only the edges of the largest connected component.

    With ``directed=True, strong=True`` an edge is kept when both of its
    end nodes belong to the largest strongly connected component.
    """
    labels = component_labels(edges, directed=directed, strong=strong)
    if len(labels) == 0:
        return edges.copy()
    main = set(labels.index[labels.to_numpy() == 0])
    keep = edges["u"].isin(main) & edges["v"].isin(main)
    return edges.loc[keep].copy()


def clean_network(edges: gpd.GeoDataFrame, remove_loops: bool = True, drop_duplicates: bool = True,
                  keep_largest_component: bool = False, directed: bool = False, strong: bool = False
                  ) -> gpd.GeoDataFrame:
    """
    Apply the usual cleaning steps to an edge table.

    1. remove rows without ids or valid geometry,
    2. remove self-loops (*remove_loops*),
    3. remove duplicated edges (*drop_duplicates*),
    4. keep the largest (weakly, or strongly with *strong*) connected
       component (*keep_largest_component*).

    Parameters
    ----------
    edges : GeoDataFrame
    remove_loops, drop_duplicates, keep_largest_component : bool
    directed : bool
        Treat rows as arcs (affects duplicates and components).
    strong : bool
        Use strongly connected components when *directed*.

    Returns
    -------
    GeoDataFrame
        A cleaned copy; the input is not modified.
    """
    cleaned = remove_invalid(edges)
    if remove_loops:
        cleaned = remove_self_loops(cleaned)
    if drop_duplicates:
        cleaned = remove_duplicates(cleaned, directed=directed)
    if keep_largest_component:
        cleaned = largest_component(cleaned, directed=directed, strong=strong)
    logger.debug("clean_network: %d -> %d edges", len(edges), len(cleaned))
    return cleaned
