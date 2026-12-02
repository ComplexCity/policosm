"""
Multi-layer networks: one edge table, a ``layer`` column per edge.

Every policosm edge producer tags its rows with a layer:

=============  ==============================================================
``road``       street network extracted by :class:`policosm.classes.roads.Roads`
               (and the walk edges of a multimodal network)
``transit``    public-transport rides (:class:`~policosm.classes.transportation.Transportation`)
``virtual``    artificial links that change layer or reach a destination:
               building access branches (:func:`~policosm.geoNetworks.add_nodes.add_nodes`),
               component connectors, stop connectors, boarding / alighting
=============  ==============================================================

Nodes are shared between layers through their ids: a node touched by edges
of two layers is a **transfer node** (a building entrance on a street, a
stop position that is also a road node, a boarding point).  Because layers
live in one table, any algorithm can be restricted to some layers
(:func:`select_layers`) or given layer-specific rules (:func:`layer_weights`)
without rebuilding the network::

    from policosm.geoNetworks import layers, travel_time

    net = layers.combine_layers(roads, transit_edges, layers=["road", "transit"])
    costs = layers.layer_weights(net, {"road": "time", "transit": "travel_time", "virtual": 30.0})
    times = travel_time.reachable_nodes(costs, sources=[origin], weight="cost", directed=True)

Custom layer names are allowed; the three above are the conventions used by
policosm itself.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping

import geopandas as gpd
import numpy as np
import pandas as pd

from policosm.geoNetworks.convert import validate_edges

logger = logging.getLogger(__name__)

__all__ = [
    "LAYER_COLUMN",
    "ROAD",
    "TRANSIT",
    "VIRTUAL",
    "LAYERS",
    "set_layer",
    "ensure_layer",
    "layer_mask",
    "select_layers",
    "combine_layers",
    "node_layers",
    "transfer_nodes",
    "layer_weights",
    "layer_summary",
]

LAYER_COLUMN = "layer"
ROAD = "road"
TRANSIT = "transit"
VIRTUAL = "virtual"
#: layers produced by policosm itself
LAYERS = (ROAD, TRANSIT, VIRTUAL)

Rule = str | float | int | Callable[[gpd.GeoDataFrame], Iterable[float]] | None


def set_layer(edges: gpd.GeoDataFrame, layer: str, column: str = LAYER_COLUMN) -> gpd.GeoDataFrame:
    """Copy of *edges* where every row belongs to *layer*."""
    validate_edges(edges)
    if not isinstance(layer, str) or not layer:
        raise ValueError("layer must be a non-empty string")
    out = edges.copy()
    out[column] = layer
    return out


def ensure_layer(edges: gpd.GeoDataFrame, default: str = ROAD, column: str = LAYER_COLUMN) -> gpd.GeoDataFrame:
    """Copy of *edges* with a layer column; missing values (or a missing column) become *default*."""
    validate_edges(edges)
    out = edges.copy()
    if column not in out.columns:
        out[column] = default
    else:
        out[column] = out[column].astype(object).where(out[column].notna(), default)
    return out


def _as_list(layers) -> list[str]:
    return [layers] if isinstance(layers, str) else list(layers)


def layer_mask(edges: gpd.GeoDataFrame, include=None, exclude=None, column: str = LAYER_COLUMN) -> np.ndarray:
    """
    Boolean mask of the rows whose layer is in *include* and not in *exclude*.

    Raises ``KeyError`` when the layer column is missing.
    """
    if column not in edges.columns:
        raise KeyError(f"edges has no {column!r} column; use set_layer() or ensure_layer() first")
    values = edges[column]
    mask = np.ones(len(edges), dtype=bool)
    if include is not None:
        mask &= values.isin(_as_list(include)).to_numpy()
    if exclude is not None:
        mask &= ~values.isin(_as_list(exclude)).to_numpy()
    return mask


def select_layers(edges: gpd.GeoDataFrame, include=None, exclude=None, column: str = LAYER_COLUMN) -> gpd.GeoDataFrame:
    """
    Rows of *edges* in the given layers.

    Parameters
    ----------
    include : str or iterable of str, optional
        Layers to keep (all when ``None``).
    exclude : str or iterable of str, optional
        Layers to drop.

    Examples
    --------
    >>> roads_only = select_layers(net, "road")
    >>> no_virtual = select_layers(net, exclude="virtual")
    """
    return edges.loc[layer_mask(edges, include, exclude, column)]


def combine_layers(*tables: gpd.GeoDataFrame, layers: Iterable[str] | None = None,
                   column: str = LAYER_COLUMN) -> gpd.GeoDataFrame:
    """
    Stack several edge tables into one multi-layer edge table.

    Parameters
    ----------
    *tables : GeoDataFrame
        Edge tables.  Node ids must be consistent across tables: equal ids
        are the same node, which is how edges of different layers meet.
    layers : iterable of str, optional
        Layer of each table.  When omitted, each table must already have a
        layer column (rows of a table may then belong to several layers).
    column : str
        Name of the layer column.

    Returns
    -------
    GeoDataFrame
        Columns are the union of the input columns (missing values are NaN).
        The index is a new integer ``edge_id``; the original labels are kept
        in ``source_index`` and the table position in ``source_table``.
        Every table is reprojected to the CRS of the first one.
    """
    if not tables:
        raise ValueError("at least one edge table is needed")
    layers = list(layers) if layers is not None else None
    if layers is not None and len(layers) != len(tables):
        raise ValueError("layers must give one layer per table")
    crs = tables[0].crs
    parts = []
    for i, table in enumerate(tables):
        validate_edges(table)
        part = set_layer(table, layers[i], column) if layers is not None else table.copy()
        if column not in part.columns or part[column].isna().any():
            raise ValueError(f"table {i} has rows without a layer; pass layers=[...]")
        if crs is not None and part.crs is not None and part.crs != crs:
            part = part.to_crs(crs)
        part = part.reset_index(names="source_index")
        part["source_table"] = i
        parts.append(part)
    combined = pd.concat(parts, ignore_index=True)
    combined.index.name = "edge_id"
    return gpd.GeoDataFrame(combined, geometry="geometry", crs=crs)


def node_layers(edges: gpd.GeoDataFrame, column: str = LAYER_COLUMN) -> pd.Series:
    """
    Layers touching each node.

    Returns
    -------
    Series
        Indexed by node id, values are sorted tuples of layer names.
    """
    if column not in edges.columns:
        raise KeyError(f"edges has no {column!r} column")
    pairs = pd.concat([
        pd.DataFrame({"node": edges["u"].to_numpy(), "layer": edges[column].to_numpy()}),
        pd.DataFrame({"node": edges["v"].to_numpy(), "layer": edges[column].to_numpy()}),
    ], ignore_index=True).drop_duplicates()
    out = pairs.groupby("node")["layer"].agg(lambda s: tuple(sorted(s)))
    out.index.name = "node_id"
    out.name = column
    return out


def transfer_nodes(edges: gpd.GeoDataFrame, between: Iterable[str] | None = None,
                   column: str = LAYER_COLUMN) -> pd.Index:
    """
    Nodes where the network changes layer.

    Parameters
    ----------
    between : iterable of str, optional
        Only nodes touching **all** of these layers (e.g.
        ``("road", "virtual")`` for building entrances on streets).  By
        default, every node touching at least two layers.
    """
    per_node = node_layers(edges, column)
    if between is None:
        mask = per_node.map(len) >= 2
    else:
        wanted = set(_as_list(between))
        if len(wanted) < 2:
            raise ValueError("between needs at least two layers")
        mask = per_node.map(lambda layers: wanted <= set(layers))
    return per_node.index[mask.to_numpy(dtype=bool)]


def _evaluate_rule(rule: Rule, rows: gpd.GeoDataFrame, layer: str) -> np.ndarray:
    if isinstance(rule, str):
        if rule == "length" and "length" not in rows.columns:
            return rows.geometry.length.to_numpy(dtype=float)
        if rule not in rows.columns:
            raise KeyError(f"rule for layer {layer!r}: column {rule!r} not found")
        return pd.to_numeric(rows[rule], errors="coerce").to_numpy(dtype=float)
    if isinstance(rule, (int, float, np.number)) and not isinstance(rule, bool):
        return np.full(len(rows), float(rule))
    if callable(rule):
        values = np.asarray(rule(rows), dtype=float)
        if values.shape != (len(rows),):
            raise ValueError(f"rule for layer {layer!r} must return one value per edge")
        return values
    raise TypeError(f"invalid rule for layer {layer!r}: {rule!r} (use a column name, a number, a callable or None)")


def layer_weights(edges: gpd.GeoDataFrame, rules: Mapping[str, Rule], default: Rule = None,
                  column: str = "cost", layer_column: str = LAYER_COLUMN) -> gpd.GeoDataFrame:
    """
    Apply layer-specific cost rules and return the usable edges with a cost column.

    Parameters
    ----------
    edges : GeoDataFrame
        Multi-layer edge table.
    rules : mapping layer -> rule
        A rule is

        * a column name — its values are the cost (``"length"`` falls back to
          the geometry length), e.g. ``"time"`` on roads, ``"travel_time"``
          on transit;
        * a number — the same cost for every edge of the layer, e.g. ``0``
          for free virtual branches or ``120`` for a transfer penalty;
        * a callable ``f(rows) -> array`` — any rule computed from the rows
          of the layer, e.g. ``lambda r: r.time * np.where(r.bicycle_safety < 2, 3, 1)``;
        * ``None`` — the layer is forbidden: its rows are removed.
    default : rule
        Rule for layers absent from *rules* (``None``: removed).
    column : str
        Name of the cost column.

    Returns
    -------
    GeoDataFrame
        A copy of the allowed rows with *column* added, ready for
        ``reachable_nodes(..., weight=column)``, ``IsochroneCalculator(weight=column)``
        or centralities with ``weight=column``.

    Raises
    ------
    ValueError
        If a rule yields negative or missing costs (shortest paths need
        finite non-negative weights).
    """
    if layer_column not in edges.columns:
        raise KeyError(f"edges has no {layer_column!r} column")
    out = edges.copy()
    cost = pd.Series(np.nan, index=out.index, dtype=float)
    keep = np.zeros(len(out), dtype=bool)
    for layer in pd.unique(out[layer_column]):
        mask = (out[layer_column] == layer).to_numpy()
        rule = rules.get(layer, default)
        if rule is None:
            continue
        values = _evaluate_rule(rule, out.loc[mask], layer)
        if np.any(~np.isfinite(values)) or np.any(values < 0):
            raise ValueError(f"rule for layer {layer!r} produced negative or missing costs")
        cost.loc[mask] = values
        keep |= mask
    out[column] = cost
    dropped = int((~keep).sum())
    if dropped:
        logger.debug("layer_weights: %d edges of forbidden layers removed", dropped)
    return out.loc[keep]


def layer_summary(edges: gpd.GeoDataFrame, column: str = LAYER_COLUMN) -> pd.DataFrame:
    """Edges, nodes, total length and transfer nodes per layer."""
    if column not in edges.columns:
        raise KeyError(f"edges has no {column!r} column")
    per_node = node_layers(edges, column)
    rows = []
    for layer, group in edges.groupby(column, sort=True):
        nodes = pd.unique(np.concatenate([group["u"].to_numpy(), group["v"].to_numpy()]))
        transfers = int(per_node.loc[nodes].map(len).gt(1).sum())
        rows.append({"layer": layer, "edges": len(group), "nodes": len(nodes),
                     "length": float(group.geometry.length.sum()), "transfer_nodes": transfers})
    return pd.DataFrame(rows, columns=["layer", "edges", "nodes", "length", "transfer_nodes"]).set_index("layer")
