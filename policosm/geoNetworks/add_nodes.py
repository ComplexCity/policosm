r"""
Link off-network points (buildings, stations, amenities...) to a road network.

::

        a          a                         a           a
                                             |           |
    u ------------------ v     becomes   u --ax---------ax----- v

Each point ``a`` is projected on its nearest edge ``u - v``.  The edge is
split at the projection ``ax`` (several points may split the same edge) and
a connector ``a - ax`` is added.  Points that project beyond an extremity, or
exactly on a vertex, reuse that vertex.  The result is still a valid edge
table, so it can be used for routing, isochrones or accessibility measures.

Ported from the ``link-buildings-roads`` notebook (2020), with its bugs
fixed: column-name based rows instead of positional tuples, deterministic
node ids instead of ``hash()``, v-side points attached to ``v``, points on a
vertex kept, directed tables supported, ``pd.concat`` instead of
``DataFrame.append``.

Created in November 2020 in ComplexCity Lab, rewritten in 2026.
@author: github.com/fpfaende
"""

from __future__ import annotations

import logging
from numbers import Number

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.ops import substring

from policosm.geoNetworks.components import _append_rows, connector_attributes
from policosm.geoNetworks.layers import LAYER_COLUMN, ROAD, VIRTUAL, ensure_layer
from policosm.geoNetworks.convert import validate_edges
from policosm.geoNetworks.snap_to_network import NetworkSnapper, as_points

logger = logging.getLogger(__name__)

__all__ = ["add_nodes", "connect_points", "new_node_ids"]

_TOLERANCE = 1e-6  # metres: projections closer than this to a vertex reuse it


def new_node_ids(edges: gpd.GeoDataFrame, count: int) -> list[int]:
    """
    *count* new negative node ids that do not collide with the ids of *edges*.

    Ids are deterministic: ``min(0, smallest numeric id) - 1`` downwards.
    """
    numeric = [n for n in pd.unique(np.concatenate([edges["u"].to_numpy(), edges["v"].to_numpy()]))
               if isinstance(n, Number) and not isinstance(n, bool)]
    start = min([0] + [int(n) for n in numeric]) - 1
    return list(range(start, start - count, -1))


def _find_twin(edges: gpd.GeoDataFrame, label, by_pair: dict) -> object | None:
    """Label of the reverse arc ``v -> u`` drawn on the same (reversed) geometry, if any."""
    row = edges.loc[label]
    reversed_geometry = shapely.reverse(row.geometry)
    for other in by_pair.get((row["v"], row["u"]), ()):
        if other != label and shapely.equals_exact(edges.geometry.loc[other], reversed_geometry,
                                                   tolerance=_TOLERANCE):
            return other
    return None


def _split_rows(row: pd.Series, positions: list[float], node_ids: list, geometry_name: str) -> list[dict]:
    """Split *row* at the sorted along-distances *positions* whose nodes are *node_ids*."""
    line = row[geometry_name]
    cuts = [0.0] + list(positions) + [line.length]
    nodes = [row["u"]] + list(node_ids) + [row["v"]]
    pieces = []
    for i in range(len(cuts) - 1):
        piece = row.to_dict()
        piece["u"], piece["v"] = nodes[i], nodes[i + 1]
        piece[geometry_name] = substring(line, cuts[i], cuts[i + 1])
        if "osm_id" in piece and piece["osm_id"] is not None:
            piece["osm_id"] = f"{piece['osm_id']}-s{i}"
        if "path" in piece:
            piece["path"] = [nodes[i], nodes[i + 1]]
        if "length" in piece:
            piece["length"] = piece[geometry_name].length
        pieces.append(piece)
    return pieces


def add_nodes(edges: gpd.GeoDataFrame, points, point_ids=None, max_distance: float | None = None,
              connector_attributes_: dict | None = None, directed: bool = False, mode: str | None = None,
              **kwargs) -> tuple[gpd.GeoDataFrame, pd.DataFrame]:
    """
    Add *points* to the network by splitting their nearest edges.

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table in a projected CRS.
    points : Point, sequence of Points, GeoSeries or GeoDataFrame
        Points to link (use ``gdf.centroid`` or ``representative_point()``
        for polygons such as buildings).
    point_ids : sequence, optional
        Node id of every point; new negative ids by default
        (see :func:`new_node_ids`).
    max_distance : float, optional
        Points farther from the network are not linked.
    connector_attributes_ : dict, optional
        Attribute overrides for the connector edges (see
        :data:`policosm.geoNetworks.components.CONNECTOR_DEFAULTS`).  The
        keyword ``connector_attributes`` is accepted as an alias.
    directed : bool
        Rows are arcs.  The reverse arc of a two-way street (``v -> u`` with
        the same geometry reversed) is split at the same places, and
        connectors are added in both directions.
    mode : {'foot', 'bicycle', 'motorcar'}, optional
        Only snap to edges usable by this mode.

    Returns
    -------
    edges : GeoDataFrame
        New edge table (split edges replaced by their pieces, connectors
        appended with ``osm_id`` values ``access-<n>``).  Connectors are in
        the ``virtual`` layer; rows without a ``layer`` are given ``road``
        (see :mod:`policosm.geoNetworks.layers`).
    mapping : DataFrame
        Indexed like *points*: ``node_id`` (the node of the point, NaN when
        not linked), ``edge`` (label of the snapped original edge),
        ``projection_node`` (node on the network) and ``distance``.
    """
    validate_edges(edges, require_projected=True)
    edges = ensure_layer(edges, default=ROAD)
    overrides = {LAYER_COLUMN: VIRTUAL, **dict(kwargs.pop("connector_attributes", None) or connector_attributes_ or {})}
    if kwargs:
        raise TypeError(f"unexpected keyword argument(s): {sorted(kwargs)}")
    series = as_points(points)
    n_points = len(series)
    if point_ids is not None and len(point_ids) != n_points:
        raise ValueError("point_ids must have one id per point")
    mapping = pd.DataFrame({"node_id": pd.Series([np.nan] * n_points, dtype=object),
                            "edge": pd.Series([None] * n_points, dtype=object),
                            "projection_node": pd.Series([np.nan] * n_points, dtype=object),
                            "distance": np.full(n_points, np.nan)}, index=series.index)
    if n_points == 0:
        return edges.copy(), mapping

    snaps = NetworkSnapper(edges, mode=mode).snap_many(series)
    if max_distance is not None:
        snaps = snaps[snaps["distance"] <= max_distance]
    ids = list(point_ids) if point_ids is not None else None
    fresh = iter(new_node_ids(edges, 2 * n_points))
    position = {label: i for i, label in enumerate(series.index)}
    geometry_name = edges.geometry.name

    twins: dict = {}
    if directed:
        by_pair: dict = {}
        for label, u, v in zip(edges.index, edges["u"], edges["v"]):
            by_pair.setdefault((u, v), []).append(label)
        order = {label: i for i, label in enumerate(edges.index)}
        for label in pd.unique(snaps["edge"]):
            twin = _find_twin(edges, label, by_pair)
            twins[label] = twin
            if twin is not None:
                twins[twin] = label
        # points snapped on the second arc of a two-way street are moved to the first one
        swap = np.array([twins.get(e) is not None and order[twins[e]] < order[e] for e in snaps["edge"]], dtype=bool)
        if swap.any():
            snaps = snaps.copy()
            snaps.loc[swap, "along"] = snaps.loc[swap, "edge_length"] - snaps.loc[swap, "along"]
            snaps.loc[swap, "edge"] = [twins[e] for e in snaps.loc[swap, "edge"]]

    removed, new_rows, connectors = [], [], []
    for label, group in snaps.groupby("edge", sort=False):
        row = edges.loc[label]
        length = row[geometry_name].length
        group = group.sort_values("along", kind="stable")
        interior_positions: list[float] = []
        interior_nodes: list = []
        for point_label, snap in group.iterrows():
            along = snap["along"]
            if along <= _TOLERANCE:
                projection = row["u"]
            elif along >= length - _TOLERANCE:
                projection = row["v"]
            elif interior_positions and abs(along - interior_positions[-1]) <= _TOLERANCE:
                projection = interior_nodes[-1]
            else:
                projection = next(fresh)
                interior_positions.append(float(along))
                interior_nodes.append(projection)
            i = position[point_label]
            if snap["distance"] <= _TOLERANCE:
                node = projection if ids is None else ids[i]
            else:
                node = next(fresh) if ids is None else ids[i]
            mapping.at[point_label, "node_id"] = node
            mapping.at[point_label, "edge"] = label
            mapping.at[point_label, "projection_node"] = projection
            mapping.at[point_label, "distance"] = snap["distance"]
            if node != projection:
                point = series.loc[point_label]
                connectors.append((node, projection, shapely.linestrings([point.coords[0],
                                                                          snap["projected"].coords[0]])))
        if interior_positions:
            removed.append(label)
            new_rows += _split_rows(row, interior_positions, interior_nodes, geometry_name)
            if directed:
                twin = twins.get(label)
                if twin is not None:
                    removed.append(twin)
                    twin_row = edges.loc[twin]
                    new_rows += _split_rows(twin_row, [length - p for p in reversed(interior_positions)],
                                            list(reversed(interior_nodes)), geometry_name)

    base = connector_attributes(edges.columns, overrides)
    connector_rows = []
    for k, (a, b, line) in enumerate(connectors):
        pairs = [(a, b, line)] + ([(b, a, shapely.reverse(line))] if directed else [])
        for j, (u, v, geom) in enumerate(pairs):
            record = dict(base)
            record.update({"u": u, "v": v, geometry_name: geom})
            if "osm_id" in edges.columns:
                record["osm_id"] = f"access-{k}" + ("-r" if j else "")
            if "path" in edges.columns:
                record["path"] = [u, v]
            if "length" in edges.columns:
                record["length"] = geom.length
            connector_rows.append(record)

    kept = edges.drop(index=removed)
    rows = [{**r, "geometry": r.pop(geometry_name)} if geometry_name != "geometry" else r
            for r in new_rows + connector_rows]
    start = int(edges.index.max()) + 1 if pd.api.types.is_integer_dtype(edges.index.dtype) and len(edges) else None
    result = _append_rows(kept, rows, start=start)
    logger.debug("add_nodes: %d points linked, %d edges split, %d connectors", int(mapping["node_id"].notna().sum()),
                 len(removed), len(connector_rows))
    return result, mapping


def connect_points(edges: gpd.GeoDataFrame, points, crs=None, max_distance: float | None = None,
                   directed: bool = False, mode: str | None = None) -> tuple[gpd.GeoDataFrame, pd.Series]:
    """
    Put any locations on the network, ready for network calculations: the simple form of :func:`add_nodes`.

    Each location is linked to its nearest edge (split at the projection, plus a short connector), and gets a
    node id to use as a source or target (``reachable_nodes``, ``isochrone_coverage``, ``shortest paths``...).

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table in a projected CRS.
    points : (x, y) tuple, list of tuples, shapely geometry, sequence of geometries, GeoSeries or GeoDataFrame
        Locations. Polygons and lines (buildings, parks...) use a point inside them. A GeoSeries or GeoDataFrame
        is reprojected to the CRS of *edges*.
    crs : optional
        CRS of plain coordinates and geometries, e.g. ``4326`` for (lon, lat); default the CRS of *edges*.
    max_distance : float, optional
        Locations farther from the network (m) are not linked.
    directed, mode :
        As in :func:`add_nodes` (rows are arcs; only snap to edges open to this mode).

    Returns
    -------
    edges : GeoDataFrame
        The network with the new nodes and connectors.
    node_ids : Series
        Node id of every location (indexed like *points*), ``NaN`` when not linked.

    Examples
    --------
    >>> network, ids = connect_points(edges, [(4.8357, 45.7640), (4.8320, 45.7578)], crs=4326)
    >>> reachable_nodes(network, ids.dropna(), cutoff=900, weight="time")  # doctest: +SKIP
    """
    from shapely.geometry import Point
    from shapely.geometry.base import BaseGeometry

    if isinstance(points, (gpd.GeoDataFrame, gpd.GeoSeries)):
        series = points.geometry if isinstance(points, gpd.GeoDataFrame) else points
        if series.crs is None:
            series = series.set_crs(crs if crs is not None else edges.crs)
    else:
        if isinstance(points, BaseGeometry):
            items = [points]
        elif isinstance(points, tuple) and len(points) in (2, 3) and np.isscalar(points[0]):
            items = [Point(points)]
        else:
            items = [p if isinstance(p, BaseGeometry) else Point(p) for p in points]
        series = gpd.GeoSeries(items, crs=crs if crs is not None else edges.crs)
    if edges.crs is not None and series.crs != edges.crs:
        series = series.to_crs(edges.crs)
    not_points = series.geom_type != "Point"
    if not_points.any():
        series = series.copy()
        series[not_points] = series[not_points].representative_point()
    network, mapping = add_nodes(edges, series, max_distance=max_distance, directed=directed, mode=mode)
    return network, mapping["node_id"].rename("node_id")
