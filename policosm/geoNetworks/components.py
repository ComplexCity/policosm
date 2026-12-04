"""
Connect the disconnected parts of a network.

OSM extracts often contain small islands (a footway not connected to the
street, a private road clipped by the extract boundary...).  Instead of
dropping them, :func:`connect_components` links each of them to the main
component with a short artificial edge.

Created in February 2017 in ComplexCity Lab, rewritten in 2026.
@author: github.com/fpfaende
"""

from __future__ import annotations

import logging

import geopandas as gpd
import pandas as pd
import shapely
from scipy.spatial import cKDTree

from policosm.geoNetworks.clean import component_labels
from policosm.geoNetworks.convert import nodes_from_edges, validate_edges
from policosm.geoNetworks.layers import LAYER_COLUMN, ROAD, VIRTUAL, ensure_layer

logger = logging.getLogger(__name__)

__all__ = ["CONNECTOR_DEFAULTS", "connector_attributes", "connect_components"]

#: attributes given to artificial edges (connectors) when the column exists in the edge table
CONNECTOR_DEFAULTS = {
    "highway": "path",
    "one_way": False,
    "level": 2,
    "lanes": 1,
    "width": 1.5,
    "bicycle": True,
    "bicycle_safety": 1,
    "foot": True,
    "foot_safety": 1,
    "max_speed": -1,
    "motorcar": False,
}


def connector_attributes(columns, overrides: dict | None = None) -> dict:
    """
    Attribute values for an artificial edge of an edge table with *columns*.

    Columns of :data:`CONNECTOR_DEFAULTS` that exist in *columns* get their
    default value; *overrides* always win (and may add new columns).
    """
    attributes = {k: v for k, v in CONNECTOR_DEFAULTS.items() if k in set(columns)}
    attributes.update(overrides or {})
    return attributes


def _append_rows(edges: gpd.GeoDataFrame, rows: list[dict], start: int | None = None) -> gpd.GeoDataFrame:
    """
    Append *rows* (dicts with a ``geometry`` key) to *edges*.

    New rows get integer labels from *start* (default: max label + 1) when
    the index is an integer index, otherwise unused ``added-<k>`` labels.
    """
    if not rows:
        return edges.copy()
    new = gpd.GeoDataFrame(rows, geometry="geometry", crs=edges.crs)
    if pd.api.types.is_integer_dtype(edges.index.dtype) or len(edges) == 0:
        if start is None:
            start = (int(edges.index.max()) + 1) if len(edges) else 0
        new.index = pd.RangeIndex(start, start + len(new))
    else:
        existing = set(edges.index)
        labels, k = [], 0
        while len(labels) < len(new):
            candidate = f"added-{k}"
            if candidate not in existing:
                labels.append(candidate)
            k += 1
        new.index = labels
    new.index.name = edges.index.name
    out = pd.concat([edges, new])
    return gpd.GeoDataFrame(out, geometry=edges.geometry.name, crs=edges.crs)


def connect_components(edges: gpd.GeoDataFrame, max_distance: float | None = None, directed: bool = False,
                       highway: str = "path", level: int = 2, attributes: dict | None = None
                       ) -> gpd.GeoDataFrame:
    """
    Link every secondary (weakly) connected component to the main one.

    For each component other than the largest, the closest pair of nodes
    (component node, main-component node) is joined by a straight edge.
    Distances are Euclidean, so *edges* should use a projected CRS.

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table.
    max_distance : float, optional
        Components farther than this distance from the main component are
        left unconnected.
    directed : bool
        If True, connectors are added in both directions (two rows).
    highway, level : str, int
        Highway tag and level given to the connectors.
    attributes : dict, optional
        Extra attribute values for connectors (override
        :data:`CONNECTOR_DEFAULTS`).

    Returns
    -------
    GeoDataFrame
        A copy of *edges* with the connector rows appended; connectors have
        ``osm_id`` values ``connector-<n>`` (when the column exists) and
        belong to the ``virtual`` layer; rows without a ``layer`` are given
        ``road`` (see :mod:`policosm.geoNetworks.layers`).
    """
    validate_edges(edges)
    if len(edges) == 0:
        return edges.copy()
    labels = component_labels(edges)
    if labels.max() == 0:
        return edges.copy()

    nodes = nodes_from_edges(edges)
    nodes = nodes.join(labels)
    main = nodes[nodes["component"] == 0]
    others = nodes[nodes["component"] != 0]

    tree = cKDTree(main[["x", "y"]].to_numpy())
    distances, nearest = tree.query(others[["x", "y"]].to_numpy(), k=1)
    candidates = pd.DataFrame({"component": others["component"].to_numpy(), "distance": distances,
                               "source": others.index.to_numpy(),
                               "target": main.index.to_numpy()[nearest]})
    best = candidates.loc[candidates.groupby("component")["distance"].idxmin()]
    if max_distance is not None:
        skipped = best["distance"] > max_distance
        if skipped.any():
            logger.info("%d component(s) farther than %s left unconnected", int(skipped.sum()), max_distance)
        best = best.loc[~skipped]

    overrides = {"highway": highway, "level": level, LAYER_COLUMN: VIRTUAL}
    overrides.update(attributes or {})
    edges = ensure_layer(edges, default=ROAD)
    base = connector_attributes(edges.columns, overrides)
    rows = []
    for n, (source, target) in enumerate(zip(best["source"], best["target"])):
        a = (nodes.at[source, "x"], nodes.at[source, "y"])
        b = (nodes.at[target, "x"], nodes.at[target, "y"])
        pairs = [(source, target, [a, b])]
        if directed:
            pairs.append((target, source, [b, a]))
        for k, (u, v, coords) in enumerate(pairs):
            row = dict(base)
            row.update({"u": u, "v": v, "geometry": shapely.linestrings(coords)})
            if "osm_id" in edges.columns:
                row["osm_id"] = f"connector-{n}" + ("-r" if k else "")
            rows.append(row)
    logger.debug("connect_components: %d connectors added", len(rows))
    return _append_rows(edges, rows)
