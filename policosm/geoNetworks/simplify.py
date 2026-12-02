"""
Topological simplification of road networks.

A node that only links two edges of the same kind (a *false node*, typically a
shape point of an OSM way or the junction between two ways of the same
highway class) carries no topological information.  The functions of this
module merge every chain ``u - x1 - x2 - ... - v`` of such nodes into a
single edge ``u - v`` whose geometry is the concatenation of the chain
geometries and whose ``path`` column records the nodes that were removed.

The implementation is pure Python (dictionaries of adjacency) and runs in
linear time in the number of edges.

Created in February 2017 in ComplexCity Lab, rewritten in 2026.
@author: github.com/fpfaende
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Iterable, Sequence

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from policosm.geoNetworks.convert import validate_edges

logger = logging.getLogger(__name__)

__all__ = ["simplify_undirected_as_dataframe", "simplify_directed_as_dataframe", "simplify"]

_RESERVED = ("u", "v", "path")


def _prepare(df: gpd.GeoDataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Copy *df* with a positional index; keep a named index as a regular column."""
    validate_edges(df)
    table = df.copy()
    if table.index.name is not None and table.index.name not in table.columns and table.index.name != "edge_id":
        table = table.reset_index()
    else:
        table = table.reset_index(drop=True)
    geometry = df.geometry.name
    attributes = [c for c in table.columns if c not in _RESERVED and c != geometry]
    return table, attributes


def _merge_keys(table: pd.DataFrame, merge_on: Iterable[str] | None) -> list[tuple]:
    """Hashable key per row made of the *merge_on* attributes (NaN compares equal)."""
    columns = [c for c in (merge_on or ()) if c in table.columns]
    if not columns:
        return [()] * len(table)
    values = table[columns].astype(object).where(table[columns].notna(), None)
    return [tuple(row) for row in values.itertuples(index=False, name=None)]


def _join_coordinates(coord_arrays: Sequence[np.ndarray]) -> np.ndarray:
    """Concatenate oriented coordinate arrays, dropping the repeated junction points."""
    parts = [coord_arrays[0]] + [c[1:] for c in coord_arrays[1:]]
    return np.concatenate(parts)


def _build_output(table: pd.DataFrame, attributes: list[str], chains: list[tuple[list[int], list[bool], list]],
                  geometry_name: str, crs) -> gpd.GeoDataFrame:
    """
    Assemble the simplified edge table.

    Each chain is ``(rows, reversed_flags, nodes)``: the original row positions
    in travel order, whether each row is travelled against its u -> v
    direction, and the node sequence.
    """
    coords = shapely.get_coordinates(table[geometry_name].to_numpy(), include_z=False)
    counts = shapely.get_num_coordinates(table[geometry_name].to_numpy())
    offsets = np.concatenate([[0], np.cumsum(counts)])

    def oriented(row: int, rev: bool) -> np.ndarray:
        segment = coords[offsets[row]:offsets[row + 1]]
        return segment[::-1] if rev else segment

    first_rows = [rows[0] for rows, _, _ in chains]
    out = table.iloc[first_rows][attributes].reset_index(drop=True) if attributes else pd.DataFrame(
        index=range(len(chains)))
    geometries = []
    for rows, flags, _ in chains:
        if len(rows) == 1:
            geom = table[geometry_name].iat[rows[0]]
            geometries.append(shapely.reverse(geom) if flags[0] else geom)
        else:
            geometries.append(shapely.linestrings(_join_coordinates([oriented(r, f) for r, f in zip(rows, flags)])))
    out.insert(0, "u", [nodes[0] for _, _, nodes in chains])
    out.insert(1, "v", [nodes[-1] for _, _, nodes in chains])
    out.insert(2, "path", [list(nodes) for _, _, nodes in chains])
    if "osm_id" in out.columns:
        out["osm_id"] = out["osm_id"].astype(str).str.split("-").str[0]
    out.index.name = "edge_id"
    return gpd.GeoDataFrame(out, geometry=gpd.GeoSeries(geometries, index=out.index, crs=crs), crs=crs)


def simplify_undirected_as_dataframe(df: gpd.GeoDataFrame, merge_on: Iterable[str] | None = ("highway",)
                                     ) -> gpd.GeoDataFrame:
    r"""
    Simplify an undirected network stored in an edge table.

    ``u -- x -- v`` becomes ``u -- v`` with ``path == [u, x, v]`` when node
    ``x`` has degree 2, two distinct neighbours, and both edges have the same
    values in *merge_on*.  A closed chain of such nodes (an isolated ring)
    keeps one anchor node and becomes a self-loop.

    Parameters
    ----------
    df : GeoDataFrame
        Edge table with ``u``, ``v``, ``geometry`` and any attribute columns.
        It is not modified.
    merge_on : iterable of str, optional
        Columns that must be equal for two edges to be merged.  Missing
        columns are ignored; ``None`` or ``()`` merges regardless of
        attributes.

    Returns
    -------
    GeoDataFrame
        Indexed by ``edge_id`` with columns ``u``, ``v``, ``path`` (node
        sequence), the attributes of the first edge of each chain
        (``osm_id`` truncated to the way id) and the merged ``geometry``
        oriented from ``u`` to ``v``.
    """
    table, attributes = _prepare(df)
    geometry_name = df.geometry.name
    if len(table) == 0:
        return _build_output(table, attributes, [], geometry_name, df.crs)

    us = table["u"].tolist()
    vs = table["v"].tolist()
    keys = _merge_keys(table, merge_on)

    incident: dict = defaultdict(list)
    for i, (a, b) in enumerate(zip(us, vs)):
        incident[a].append(i)
        incident[b].append(i)  # a self-loop appears twice: degree 2 but not interior

    def other(row: int, node) -> object:
        return vs[row] if us[row] == node else us[row]

    interior = set()
    for node, rows in incident.items():
        if len(rows) != 2 or rows[0] == rows[1]:
            continue
        r1, r2 = rows
        if us[r1] == vs[r1] or us[r2] == vs[r2]:
            continue
        if other(r1, node) == other(r2, node):
            continue
        if keys[r1] == keys[r2]:
            interior.add(node)

    used = np.zeros(len(table), dtype=bool)
    chains = []

    def walk(start, row: int) -> None:
        rows, flags, nodes = [], [], [start]
        current = start
        while True:
            used[row] = True
            rows.append(row)
            flags.append(us[row] != current)
            current = other(row, current)
            nodes.append(current)
            if current not in interior or current == start:
                break
            r1, r2 = incident[current]
            row = r2 if r1 == row else r1
            if used[row]:  # pragma: no cover - defensive, cannot happen on consistent input
                break
        chains.append((rows, flags, nodes))

    anchors = [n for n in incident if n not in interior]
    for anchor in anchors:
        for row in incident[anchor]:
            if not used[row]:
                walk(anchor, row)
    # remaining edges form isolated rings made only of interior nodes
    for row in range(len(table)):
        if not used[row]:
            anchor = min((us[row], vs[row]), key=lambda n: (str(type(n)), n))
            walk(anchor, row)
            logger.debug("isolated ring anchored at node %s", anchor)

    logger.debug("simplified %d undirected edges into %d", len(table), len(chains))
    return _build_output(table, attributes, chains, geometry_name, df.crs)


def simplify_directed_as_dataframe(df: gpd.GeoDataFrame, merge_on: Iterable[str] | None = ("highway",)
                                   ) -> gpd.GeoDataFrame:
    r"""
    Simplify a directed network stored in an edge table (one row per arc).

    A node ``x`` is removed when it is

    * a one-way pass-through: in-degree 1, out-degree 1, predecessor !=
      successor, and both arcs have the same *merge_on* values; or
    * a two-way pass-through: in/out-degree 2 with exactly two neighbours
      ``a`` and ``b`` such that ``a -> x -> b`` and ``b -> x -> a`` both have
      equal *merge_on* values.

    ``a -> x -> b`` then becomes ``a -> b`` with ``path == [a, x, b]``.
    Isolated rings keep one anchor node.

    Parameters
    ----------
    df : GeoDataFrame
        Edge table, each row being the arc ``u -> v``.  It is not modified.
    merge_on : iterable of str, optional
        Columns that must be equal along a merged chain (default
        ``("highway",)``).

    Returns
    -------
    GeoDataFrame
        Same layout as :func:`simplify_undirected_as_dataframe`; geometries
        are oriented in the travel direction.
    """
    table, attributes = _prepare(df)
    geometry_name = df.geometry.name
    if len(table) == 0:
        return _build_output(table, attributes, [], geometry_name, df.crs)

    us = table["u"].tolist()
    vs = table["v"].tolist()
    keys = _merge_keys(table, merge_on)

    out_rows: dict = defaultdict(list)
    in_rows: dict = defaultdict(list)
    for i, (a, b) in enumerate(zip(us, vs)):
        out_rows[a].append(i)
        in_rows[b].append(i)
    nodes = set(out_rows) | set(in_rows)

    # successor row of an arc entering an interior node
    next_row: dict[int, int] = {}
    interior = set()
    for node in nodes:
        ins, outs = in_rows.get(node, []), out_rows.get(node, [])
        if any(us[r] == vs[r] for r in ins + outs):
            continue
        if len(ins) == 1 and len(outs) == 1:
            r_in, r_out = ins[0], outs[0]
            if us[r_in] != vs[r_out] and keys[r_in] == keys[r_out]:
                interior.add(node)
                next_row[r_in] = r_out
        elif len(ins) == 2 and len(outs) == 2:
            preds = {us[r]: r for r in ins}
            succs = {vs[r]: r for r in outs}
            if len(preds) != 2 or set(preds) != set(succs):
                continue
            a, b = preds
            if keys[preds[a]] == keys[succs[b]] and keys[preds[b]] == keys[succs[a]]:
                interior.add(node)
                next_row[preds[a]] = succs[b]
                next_row[preds[b]] = succs[a]

    used = np.zeros(len(table), dtype=bool)
    chains = []

    def walk(start, row: int) -> None:
        rows, path = [], [start]
        while True:
            used[row] = True
            rows.append(row)
            current = vs[row]
            path.append(current)
            if current not in interior or current == start:
                break
            row = next_row[row]
            if used[row]:  # pragma: no cover - defensive
                break
        chains.append((rows, [False] * len(rows), path))

    anchors = [n for n in nodes if n not in interior]
    for anchor in sorted(anchors, key=lambda n: (str(type(n)), n)):
        for row in out_rows.get(anchor, []):
            if not used[row]:
                walk(anchor, row)
    for row in range(len(table)):
        if not used[row]:
            anchor = us[row]
            for out in out_rows[anchor]:
                if not used[out]:
                    walk(anchor, out)
            logger.debug("isolated ring anchored at node %s", anchor)

    logger.debug("simplified %d directed edges into %d", len(table), len(chains))
    return _build_output(table, attributes, chains, geometry_name, df.crs)


def simplify(edges: gpd.GeoDataFrame, directed: bool = False, merge_on: Iterable[str] | None = ("highway",)
             ) -> gpd.GeoDataFrame:
    """
    Simplify *edges*; dispatch to the directed or undirected implementation.

    See :func:`simplify_undirected_as_dataframe` and
    :func:`simplify_directed_as_dataframe`.
    """
    if directed:
        return simplify_directed_as_dataframe(edges, merge_on=merge_on)
    return simplify_undirected_as_dataframe(edges, merge_on=merge_on)
