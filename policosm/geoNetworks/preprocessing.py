"""
Topological clean-up of street networks before morphological analysis.

OpenStreetMap networks contain artefacts that bias network metrics: dual
carriageway junctions split into many close nodes, roundabouts drawn as
rings, small gaps between lines that should meet, dangling ends stopping
just short of a street, and false nodes of degree 2.  The functions of this
module fix them and always return a valid policosm edge table (``u``, ``v``,
LineString ``geometry`` oriented from u to v, attributes kept).

New nodes receive **stable negative ids** derived from what they replace
(the merged node ids, or the rounded coordinates of a new point), so running
the same function twice on the same data gives the same ids and never
collides with positive OSM ids.

=============================  ================================================
policosm                        momepy (v0.10, now in ``neatnet``) equivalent
=============================  ================================================
remove_false_nodes              momepy.remove_false_nodes
close_gaps                      momepy.close_gaps
extend_lines                    momepy.extend_lines
consolidate_intersections       momepy.consolidate_intersections
roundabout_simplification       momepy.roundabout_simplification
=============================  ================================================

Deviations from momepy are documented in each function.
"""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import LineString, Point
from shapely.ops import substring

from policosm.geoNetworks.convert import nodes_from_edges, validate_edges

logger = logging.getLogger(__name__)

__all__ = [
    "stable_node_id",
    "add_topology",
    "remove_false_nodes",
    "close_gaps",
    "extend_lines",
    "consolidate_intersections",
    "roundabout_simplification",
]

REBUILD_METHODS = ("spider", "extend", "euclidean")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def stable_node_id(*parts) -> int:
    """
    Deterministic negative int64 id built from *parts* (md5 of their repr).

    Used for nodes created by policosm so they never clash with OSM ids.
    """
    digest = hashlib.md5(repr(parts).encode("utf-8")).hexdigest()
    return -(int(digest[:15], 16) + 1)


def _point_id(x: float, y: float, decimals: int = 6) -> int:
    return stable_node_id("point", round(float(x), decimals), round(float(y), decimals))


def _cluster_id(members) -> int:
    members = sorted(members, key=repr)
    return members[0] if len(members) == 1 else stable_node_id("cluster", *members)


def add_topology(lines: gpd.GeoDataFrame, decimals: int = 6) -> gpd.GeoDataFrame:
    """
    Add ``u``/``v`` node ids to a GeoDataFrame of lines from their end points.

    End points sharing the same coordinates (rounded to *decimals*) share an
    id.  Tables that already have ``u`` and ``v`` are returned unchanged.
    """
    if not isinstance(lines, gpd.GeoDataFrame):
        raise TypeError("lines must be a geopandas.GeoDataFrame")
    if {"u", "v"} <= set(lines.columns):
        return lines
    out = lines.copy()
    geoms = out.geometry.to_numpy()
    first, last = shapely.get_point(geoms, 0), shapely.get_point(geoms, -1)
    out["u"] = [_point_id(x, y, decimals) for x, y in zip(shapely.get_x(first), shapely.get_y(first))]
    out["v"] = [_point_id(x, y, decimals) for x, y in zip(shapely.get_x(last), shapely.get_y(last))]
    return out


def _with_endpoints(geom: LineString, start=None, end=None, mode: str = "replace") -> LineString:
    """Replace (``mode="replace"``) or prepend/append (``"extend"``) end coordinates."""
    coords = [tuple(c) for c in geom.coords]
    if mode == "replace":
        if start is not None:
            coords[0] = tuple(start)
        if end is not None:
            coords[-1] = tuple(end)
    else:
        if start is not None and tuple(start) != coords[0]:
            coords.insert(0, tuple(start))
        if end is not None and tuple(end) != coords[-1]:
            coords.append(tuple(end))
    return LineString(coords)


def _refresh_length(edges: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    edges = edges.copy()
    if "length" in edges.columns:
        edges["length"] = edges.geometry.length
    return edges


def _degree(edges: gpd.GeoDataFrame) -> pd.Series:
    return pd.concat([edges["u"], edges["v"]]).value_counts()


# ---------------------------------------------------------------------------
# false nodes
# ---------------------------------------------------------------------------

def remove_false_nodes(edges: gpd.GeoDataFrame, merge_on=None) -> gpd.GeoDataFrame:
    """
    Merge lines meeting at nodes of degree 2.

    Lines without ``u``/``v`` get them from their end coordinates first
    (:func:`add_topology`).  The merge is delegated to
    :func:`policosm.geoNetworks.simplify.simplify_undirected_as_dataframe`.

    Parameters
    ----------
    edges : GeoDataFrame
    merge_on : iterable of str, optional
        Attributes that must be equal to merge (``None`` merges regardless of
        attributes, like momepy).

    Returns
    -------
    GeoDataFrame
        Simplified edge table with a ``path`` column of merged node ids.
    """
    from policosm.geoNetworks.simplify import simplify_undirected_as_dataframe

    table = add_topology(edges)
    validate_edges(table)
    return simplify_undirected_as_dataframe(table, merge_on=merge_on)


# ---------------------------------------------------------------------------
# node clustering helpers
# ---------------------------------------------------------------------------

def _apply_clusters(edges: gpd.GeoDataFrame, node_cluster: dict, centres: dict, method: str,
                    tolerance: float, drop_inside) -> gpd.GeoDataFrame:
    """
    Re-attach edges to cluster centres.

    *node_cluster* maps an old node id to its cluster id, *centres* maps a
    cluster id to (x, y).  *drop_inside(row_position)* tells whether an edge
    with both ends in the same cluster disappears.
    """
    out = edges.copy()
    new_u, new_v, new_geom, keep = [], [], [], []
    radius = 1.5 * tolerance
    for position, (u, v, geom) in enumerate(zip(out["u"], out["v"], out.geometry)):
        cu, cv = node_cluster.get(u), node_cluster.get(v)
        nu = cu if cu is not None else u
        nv = cv if cv is not None else v
        if cu is None and cv is None:
            new_u.append(u), new_v.append(v), new_geom.append(geom), keep.append(True)
            continue
        same = cu is not None and cu == cv
        if same and (drop_inside(position) or method == "euclidean"):
            new_u.append(nu), new_v.append(nv), new_geom.append(geom), keep.append(False)
            continue
        start = centres[cu] if cu is not None else None
        end = centres[cv] if cv is not None else None
        if method == "euclidean":
            a = start if start is not None else geom.coords[0]
            b = end if end is not None else geom.coords[-1]
            geom = LineString([a, b])
        elif method == "extend":
            geom = _with_endpoints(geom, start, end, mode="extend")
        else:  # spider
            geom = _spider(geom, start, end, radius)
        new_u.append(nu), new_v.append(nv), new_geom.append(geom), keep.append(True)
    out["u"], out["v"] = new_u, new_v
    out = out.set_geometry(gpd.GeoSeries(new_geom, index=out.index, crs=edges.crs))
    out = out[np.array(keep, dtype=bool)]
    return _refresh_length(out)


def _spider(line: LineString, start, end, radius: float) -> LineString:
    """Clip *line* outside circles of *radius* around the new end nodes and join it to them."""
    length = line.length
    d_start, d_end = 0.0, length
    if start is not None:
        outside = line.difference(Point(start).buffer(radius))
        if outside.is_empty:
            d_start = length
        else:
            d_start = min(line.project(Point(part.coords[0])) for part in getattr(outside, "geoms", [outside]))
    if end is not None:
        outside = line.difference(Point(end).buffer(radius))
        if outside.is_empty:
            d_end = 0.0
        else:
            d_end = max(line.project(Point(part.coords[-1])) for part in getattr(outside, "geoms", [outside]))
    a = start if start is not None else line.coords[0]
    b = end if end is not None else line.coords[-1]
    if d_end <= d_start:
        return LineString([a, b])
    middle = substring(line, d_start, d_end)
    coords = [tuple(a)] + [tuple(c) for c in middle.coords] + [tuple(b)]
    deduplicated = [coords[0]] + [c for prev, c in zip(coords[:-1], coords[1:]) if c != prev]
    return LineString(deduplicated if len(deduplicated) > 1 else deduplicated * 2)


def _clusters_from_pairs(pairs, nodes: gpd.GeoDataFrame) -> tuple[dict, dict]:
    """Union-find over node pairs; return node -> cluster id and cluster id -> centre."""
    parent: dict = {}

    def find(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in pairs:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    groups = defaultdict(list)
    for node in list(parent):
        groups[find(node)].append(node)
    node_cluster, centres = {}, {}
    for members in groups.values():
        cid = _cluster_id(members)
        xy = nodes.loc[members, ["x", "y"]].to_numpy(dtype=float).mean(axis=0)
        centres[cid] = (float(xy[0]), float(xy[1]))
        for member in members:
            node_cluster[member] = cid
    return node_cluster, centres


# ---------------------------------------------------------------------------
# close gaps / consolidate intersections
# ---------------------------------------------------------------------------

def close_gaps(edges: gpd.GeoDataFrame, tolerance: float) -> gpd.GeoDataFrame:
    """
    Merge end nodes closer than *tolerance* into one node.

    Nodes whose ``tolerance / 2`` buffers overlap form a cluster; the
    cluster is replaced by one node at the mean position of its members and
    the line ends are moved there.  Edges whose two ends fall in the same
    cluster and that are not longer than *tolerance* are removed.

    Deviation from momepy: the new node is the mean of the member nodes
    instead of the centroid of the union of buffers (identical for two
    nodes), and node ids are updated so that the result stays a valid
    policosm edge table.  Lines without ``u``/``v`` get them first
    (:func:`add_topology`).
    """
    if tolerance <= 0:
        raise ValueError("tolerance must be positive")
    edges = add_topology(edges)
    validate_edges(edges, require_projected=True)
    if len(edges) == 0:
        return edges.copy()
    nodes = nodes_from_edges(edges)
    tree = shapely.STRtree(nodes.geometry.to_numpy())
    left, right = tree.query(nodes.geometry.to_numpy(), predicate="dwithin", distance=tolerance)
    ids = nodes.index.to_numpy()
    pairs = [(ids[a], ids[b]) for a, b in zip(left, right) if a < b]
    node_cluster, centres = _clusters_from_pairs(pairs, nodes)
    return _close(edges, node_cluster, centres, edges.geometry.length.to_numpy(), tolerance)


def _close(edges, node_cluster, centres, lengths, tolerance) -> gpd.GeoDataFrame:
    out = edges.copy()
    keep, us, vs, geoms = [], [], [], []
    for position, (u, v, geom) in enumerate(zip(out["u"], out["v"], out.geometry)):
        cu, cv = node_cluster.get(u), node_cluster.get(v)
        us.append(cu if cu is not None else u)
        vs.append(cv if cv is not None else v)
        same = cu is not None and cu == cv
        keep.append(not (same and lengths[position] <= tolerance))
        geoms.append(_with_endpoints(geom, centres.get(cu), centres.get(cv), mode="replace")
                     if (cu is not None or cv is not None) else geom)
    out["u"], out["v"] = us, vs
    out = out.set_geometry(gpd.GeoSeries(geoms, index=out.index, crs=edges.crs))
    out = out[np.array(keep, dtype=bool)]
    out = out[out.geometry.length > 0]
    return _refresh_length(out)


def consolidate_intersections(edges: gpd.GeoDataFrame, tolerance: float = 30,
                              rebuild_edges_method: str = "spider") -> gpd.GeoDataFrame:
    """
    Merge intersections connected by edges shorter than *tolerance*.

    Nodes linked by edges of length ``<= tolerance`` form clusters (complex
    junctions of dual carriageways, small roundabouts drawn as several
    nodes).  Each cluster becomes one node at the mean position of its
    members; the short edges inside it are dropped and the other edges are
    re-attached with *rebuild_edges_method*:

    * ``"spider"``: the line is clipped outside a circle of radius
      ``1.5 * tolerance`` around the new node and joined to it by a straight
      segment;
    * ``"extend"``: a straight segment from the new node to the old end is
      added;
    * ``"euclidean"``: the edge becomes a straight segment between its new
      end nodes (self-loops are dropped).

    Edges longer than *tolerance* with both ends in the same cluster become
    self-loops (except with ``"euclidean"``).  A ``length`` column is updated
    when present.
    """
    if rebuild_edges_method not in REBUILD_METHODS:
        raise ValueError(f"rebuild_edges_method must be one of {REBUILD_METHODS}")
    if tolerance <= 0:
        raise ValueError("tolerance must be positive")
    validate_edges(edges, require_projected=True)
    if len(edges) == 0:
        return edges.copy()
    lengths = edges.geometry.length.to_numpy()
    short = (lengths <= tolerance) & (edges["u"].to_numpy() != edges["v"].to_numpy())
    pairs = list(zip(edges["u"].to_numpy()[short], edges["v"].to_numpy()[short]))
    nodes = nodes_from_edges(edges)
    node_cluster, centres = _clusters_from_pairs(pairs, nodes)
    if not node_cluster:
        return edges.copy()
    return _apply_clusters(edges, node_cluster, centres, rebuild_edges_method, tolerance,
                           drop_inside=lambda position: bool(short[position]))


# ---------------------------------------------------------------------------
# extend lines
# ---------------------------------------------------------------------------

def _direction(geom: LineString, at_start: bool) -> np.ndarray:
    coords = np.asarray(geom.coords, dtype=float)[:, :2]
    if at_start:
        coords = coords[::-1]
    end = coords[-1]
    for previous in coords[-2::-1]:
        if not np.allclose(previous, end, rtol=0.0, atol=1e-9):
            vector = end - previous
            return vector / np.linalg.norm(vector)
    return np.zeros(2)


def extend_lines(edges: gpd.GeoDataFrame, tolerance: float, target: gpd.GeoDataFrame | None = None,
                 barrier: gpd.GeoDataFrame | None = None, extension: float = 0.0) -> gpd.GeoDataFrame:
    """
    Extend dangling ends (nodes of degree 1) to reach a line within *tolerance*.

    Each free end is prolonged along its last segment up to *tolerance*; if
    the prolongation hits a line, the end is moved to the nearest hit.

    * Network mode (``target=None``): the hit edge of the network is split
      at the hit point, which becomes a shared node (or the existing end node
      when the hit is one), so the dangling street is now connected.
      *extension* is ignored to keep the topology exact.
    * Target mode: lines are extended to *target* geometries (for instance a
      boundary) plus *extension*; only geometries change.

    Prolongations crossing *barrier* geometries are discarded.

    Returns
    -------
    GeoDataFrame
        Edge table with a fresh ``edge_id`` index and a ``source_edge``
        column holding the original index label of each row.
    """
    if tolerance <= 0:
        raise ValueError("tolerance must be positive")
    if extension < 0:
        raise ValueError("extension must be non-negative")
    validate_edges(edges, require_projected=True)
    out = edges.copy()
    out["source_edge"] = out.index
    out = out.reset_index(drop=True)
    out.index.name = "edge_id"
    if len(out) == 0:
        return out
    degree = _degree(out)
    network_mode = target is None
    target_geoms = out.geometry.to_numpy() if network_mode else target.geometry.to_numpy()
    tree = shapely.STRtree(target_geoms)
    barrier_union = shapely.union_all(barrier.geometry.to_numpy()) if barrier is not None else None

    geoms = list(out.geometry)
    us, vs = list(out["u"]), list(out["v"])
    splits = defaultdict(list)  # target row -> [(distance, node id, (x, y))]
    for row in range(len(out)):
        for at_start in (True, False):
            node = us[row] if at_start else vs[row]
            if degree.get(node, 0) != 1:
                continue
            geom = geoms[row]
            end = np.asarray(geom.coords[0 if at_start else -1], dtype=float)[:2]
            direction = _direction(geom, at_start)
            if not direction.any():
                continue
            ray = LineString([end, end + direction * tolerance])
            best = None
            for candidate in tree.query(ray, predicate="intersects"):
                if network_mode and candidate == row:
                    continue
                hit = ray.intersection(target_geoms[candidate])
                points = [Point(c) for part in getattr(hit, "geoms", [hit]) for c in part.coords] \
                    if not hit.is_empty else []
                for point in points:
                    distance = Point(end).distance(point)
                    if distance > 1e-9 and (best is None or distance < best[0]):
                        best = (distance, candidate, point)
            if best is None:
                continue
            distance, candidate, point = best
            if barrier_union is not None and LineString([end, (point.x, point.y)]).crosses(barrier_union):
                continue
            new_end = np.array([point.x, point.y])
            if not network_mode:
                new_end = new_end + direction * extension
                geoms[row] = _with_endpoints(geom, *((new_end, None) if at_start else (None, new_end)),
                                             mode="extend")
                continue
            hit_line = target_geoms[candidate]
            along = hit_line.project(point)
            if along <= 1e-9:
                hit_node = us[candidate]
            elif along >= hit_line.length - 1e-9:
                hit_node = vs[candidate]
            else:
                hit_node = _point_id(point.x, point.y)
                splits[candidate].append((along, hit_node, (point.x, point.y)))
            geoms[row] = _with_endpoints(geom, *((new_end, None) if at_start else (None, new_end)),
                                         mode="extend")
            if at_start:
                us[row] = hit_node
            else:
                vs[row] = hit_node

    out["u"], out["v"] = us, vs
    out = out.set_geometry(gpd.GeoSeries(geoms, index=out.index, crs=edges.crs))
    if splits:
        out = _split_rows(out, splits)
    return _refresh_length(out)


def _split_rows(edges: gpd.GeoDataFrame, splits: dict) -> gpd.GeoDataFrame:
    """Split rows at the given positions; pieces copy the attributes of their row."""
    pieces = []
    for row, cuts in splits.items():
        record = edges.iloc[row]
        line = record.geometry
        cuts = sorted({(round(d, 9), n, xy) for d, n, xy in cuts})
        distances = [0.0] + [d for d, _, _ in cuts] + [line.length]
        node_ids = [record["u"]] + [n for _, n, _ in cuts] + [record["v"]]
        for k in range(len(distances) - 1):
            piece = record.copy()
            piece["u"], piece["v"] = node_ids[k], node_ids[k + 1]
            piece[edges.geometry.name] = substring(line, distances[k], distances[k + 1])
            pieces.append(piece)
    kept = edges.drop(index=edges.index[list(splits)])
    result = pd.concat([kept, gpd.GeoDataFrame(pieces, crs=edges.crs)], ignore_index=True)
    result = gpd.GeoDataFrame(result, geometry=edges.geometry.name, crs=edges.crs)
    result.index.name = "edge_id"
    return result


# ---------------------------------------------------------------------------
# roundabouts
# ---------------------------------------------------------------------------

def roundabout_simplification(edges: gpd.GeoDataFrame, circom_threshold: float = 0.7,
                              area_threshold: float = 0.85, max_area: float | None = None) -> gpd.GeoDataFrame:
    """
    Collapse roundabouts into a single node.

    Faces of the network (polygonised edges) whose circular compactness
    ``area / (pi * r_mbc^2)`` exceeds *circom_threshold* and whose area is
    below the *area_threshold* quantile of all face areas (and below
    *max_area* when given) are considered roundabouts.  Their ring edges are
    removed, the edges touching the ring are extended with a straight
    segment to the face centroid, which becomes a new node, and a
    ``simplification_group`` column records the roundabout number
    (``-1`` for untouched edges).

    Deviation from momepy: adjacent "petal" faces are not merged
    (``include_adjacent``); edges are re-attached by node ids, not by
    geometric proximity.
    """
    if not 0 < circom_threshold <= 1:
        raise ValueError("circom_threshold must be in (0, 1]")
    if not 0 < area_threshold <= 1:
        raise ValueError("area_threshold must be in (0, 1]")
    validate_edges(edges, require_projected=True)
    out = edges.copy()
    out["simplification_group"] = -1
    if len(out) == 0:
        return out
    faces = np.asarray(shapely.get_parts(shapely.polygonize(out.geometry.to_numpy())))
    if len(faces) == 0:
        return out
    areas = shapely.area(faces)
    radii = shapely.minimum_bounding_radius(faces)
    with np.errstate(divide="ignore", invalid="ignore"):
        compactness = np.where(radii > 0, areas / (np.pi * radii ** 2), 0.0)
    limit = np.quantile(areas, area_threshold)
    selected = (compactness > circom_threshold) & (areas <= limit)
    if max_area is not None:
        selected &= areas <= max_area
    if not selected.any():
        return out

    tree = shapely.STRtree(out.geometry.to_numpy())
    drop = np.zeros(len(out), dtype=bool)
    us, vs = out["u"].tolist(), out["v"].tolist()
    geoms = list(out.geometry)
    groups = out["simplification_group"].to_numpy().copy()
    for group, face in enumerate(faces[selected]):
        ring_rows = tree.query(face.boundary.buffer(1e-6), predicate="contains")
        ring_rows = [r for r in ring_rows if not drop[r]]
        if not ring_rows:
            continue
        ring_nodes = {us[r] for r in ring_rows} | {vs[r] for r in ring_rows}
        centre_id = stable_node_id("roundabout", *sorted(ring_nodes, key=repr))
        centre = face.centroid
        centre_xy = (centre.x, centre.y)
        for r in ring_rows:
            drop[r] = True
        inner = face.buffer(1e-6)
        for r in range(len(out)):
            if drop[r] or (us[r] not in ring_nodes and vs[r] not in ring_nodes):
                continue
            start = centre_xy if us[r] in ring_nodes else None
            end = centre_xy if vs[r] in ring_nodes else None
            if start is not None and end is not None and inner.contains(geoms[r]):
                drop[r] = True  # chord inside the roundabout
                continue
            geoms[r] = _with_endpoints(geoms[r], start, end, mode="extend")
            if start is not None:
                us[r] = centre_id
            if end is not None:
                vs[r] = centre_id
            groups[r] = group
    out["u"], out["v"] = us, vs
    out["simplification_group"] = groups
    out = out.set_geometry(gpd.GeoSeries(geoms, index=out.index, crs=edges.crs))
    return _refresh_length(out[~drop])
