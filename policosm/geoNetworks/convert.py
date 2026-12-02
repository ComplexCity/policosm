"""
Conversions between policosm edge tables and graphs.

Conventions used across policosm
--------------------------------
An **edge table** is a :class:`geopandas.GeoDataFrame` with

* ``u`` and ``v``: node ids (OSM node ids for extracted networks),
* ``geometry``: a LineString going from node ``u`` to node ``v``, in a
  projected metric CRS for every metric computation,
* any number of attribute columns (``highway``, ``level``, ``lanes``,
  ``width``, ``bicycle``, ``bicycle_safety``, ``foot``, ``foot_safety``,
  ``max_speed``, ``motorcar``, ``one_way``, ``osm_id``, ``path``...).

Its index identifies edges (named ``edge_id`` after simplification).

A **node table** is a GeoDataFrame indexed by node id with Point geometries
(and ``x``/``y`` columns when produced by :func:`nodes_from_edges`).
"""

from __future__ import annotations

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import LineString

from policosm._backend import CompactGraph, build_compact_graph

__all__ = [
    "edge_weights",
    "nodes_from_edges",
    "gdf_to_nx",
    "nx_to_gdf",
    "to_compact_graph",
    "validate_edges",
]


def validate_edges(edges: gpd.GeoDataFrame, require_projected: bool = False) -> None:
    """
    Raise ``ValueError`` when *edges* is not a valid policosm edge table.

    Parameters
    ----------
    edges : GeoDataFrame
    require_projected : bool
        Also require a projected (metric) CRS.  Geographic CRSs would make
        every length expressed in degrees.
    """
    if not isinstance(edges, gpd.GeoDataFrame):
        raise TypeError("edges must be a geopandas.GeoDataFrame")
    missing = {"u", "v"} - set(edges.columns)
    if missing:
        raise ValueError(f"edges is missing required column(s): {sorted(missing)}")
    if require_projected and edges.crs is not None and edges.crs.is_geographic:
        raise ValueError("edges must use a projected (metric) CRS, not a geographic one; use .to_crs()")


def edge_weights(edges: gpd.GeoDataFrame, weight: str | None = "length") -> np.ndarray:
    """
    Return the weight of every edge as a float array.

    *weight* is a column name.  ``"length"`` (or ``None``) falls back to the
    geometry length when there is no ``length`` column.
    """
    if weight is None or (weight == "length" and "length" not in edges.columns):
        return edges.geometry.length.to_numpy(dtype=float)
    if weight not in edges.columns:
        raise KeyError(f"weight column {weight!r} not found in edges")
    return edges[weight].to_numpy(dtype=float)


def nodes_from_edges(edges: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    Build the node table from the end points of the edge geometries.

    The first coordinate of each geometry gives the position of ``u`` and the
    last one the position of ``v``.  Nodes are indexed by their id and carry
    ``x``, ``y`` and Point geometries in the CRS of *edges*.
    """
    validate_edges(edges)
    if len(edges) == 0:
        return gpd.GeoDataFrame({"x": [], "y": []}, geometry=[], crs=edges.crs,
                                index=pd.Index([], name="node_id"))
    geoms = edges.geometry.to_numpy()
    first = shapely.get_point(geoms, 0)
    last = shapely.get_point(geoms, -1)
    ids = np.concatenate([edges["u"].to_numpy(), edges["v"].to_numpy()])
    xs = np.concatenate([shapely.get_x(first), shapely.get_x(last)])
    ys = np.concatenate([shapely.get_y(first), shapely.get_y(last)])
    table = pd.DataFrame({"node_id": ids, "x": xs, "y": ys}).drop_duplicates("node_id").set_index("node_id")
    return gpd.GeoDataFrame(table, geometry=gpd.points_from_xy(table.x, table.y), crs=edges.crs)


def gdf_to_nx(edges: gpd.GeoDataFrame, nodes: gpd.GeoDataFrame | None = None, directed: bool = False,
              multigraph: bool = True, length: str = "length", attributes: bool = True) -> nx.Graph:
    """
    Convert an edge table to a networkx graph (primal approach).

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table (see module documentation).
    nodes : GeoDataFrame, optional
        Node table indexed by node id; its columns become node attributes.
        Defaults to :func:`nodes_from_edges`.
    directed : bool
        Build a directed graph where each row is the arc ``u -> v``.
    multigraph : bool
        Keep parallel edges (edge key = row index).  With ``False``, only the
        shortest parallel edge is kept.
    length : str
        Name of the edge attribute receiving the geometry length (only set
        when the column does not already exist).
    attributes : bool
        Copy every column (including ``geometry``) as edge attributes.

    Returns
    -------
    networkx.Graph | DiGraph | MultiGraph | MultiDiGraph
        ``G.graph["crs"]`` holds the CRS; nodes have ``x``, ``y`` attributes.
    """
    validate_edges(edges)
    if multigraph:
        graph = nx.MultiDiGraph() if directed else nx.MultiGraph()
    else:
        graph = nx.DiGraph() if directed else nx.Graph()
    graph.graph["crs"] = edges.crs

    if nodes is None:
        nodes = nodes_from_edges(edges)
    node_columns = [c for c in nodes.columns if c != nodes.geometry.name]
    node_records = nodes[node_columns].to_dict("index")
    if "x" not in nodes.columns:
        for nid, geom in zip(nodes.index, nodes.geometry):
            node_records[nid]["x"], node_records[nid]["y"] = geom.x, geom.y
    graph.add_nodes_from(node_records.items())

    lengths = edges.geometry.length.to_numpy(dtype=float)
    if attributes:
        records = edges.to_dict("records")
    else:
        records = [{} for _ in range(len(edges))]
    if length not in edges.columns:
        for record, value in zip(records, lengths):
            record[length] = value

    us, vs = edges["u"].to_numpy(), edges["v"].to_numpy()
    if multigraph:
        graph.add_edges_from((u, v, key, record) for u, v, key, record in zip(us, vs, edges.index, records))
    else:
        order = np.argsort(np.array([r.get(length, 0.0) for r in records]), kind="stable")[::-1]
        # insert longest first so the shortest parallel edge wins
        for i in order:
            graph.add_edge(us[i], vs[i], **records[i])
    return graph


def nx_to_gdf(graph: nx.Graph, crs=None) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """
    Convert a networkx graph to ``(nodes, edges)`` GeoDataFrames.

    Node positions come from the ``x``/``y`` attributes (or ``geometry``).
    Edge geometries come from the ``geometry`` attribute when present,
    otherwise a straight segment between the two nodes is used.  Edges get
    ``u`` and ``v`` columns (and ``key`` for multigraphs).
    """
    crs = crs if crs is not None else graph.graph.get("crs")

    node_rows = []
    for nid, data in graph.nodes(data=True):
        row = {k: val for k, val in data.items() if k != "geometry"}
        geom = data.get("geometry")
        if geom is None:
            if "x" not in data or "y" not in data:
                raise ValueError(f"node {nid!r} has no x/y attributes nor geometry")
            geom = shapely.Point(data["x"], data["y"])
        row["x"], row["y"] = geom.x, geom.y
        row["node_id"] = nid
        row["geometry"] = geom
        node_rows.append(row)
    if node_rows:
        nodes = gpd.GeoDataFrame(node_rows, geometry="geometry", crs=crs).set_index("node_id")
    else:
        nodes = gpd.GeoDataFrame({"x": [], "y": []}, geometry=[], crs=crs, index=pd.Index([], name="node_id"))

    positions = {nid: (x, y) for nid, x, y in zip(nodes.index, nodes["x"], nodes["y"])}
    edge_rows = []
    if graph.is_multigraph():
        iterator = ((u, v, k, d) for u, v, k, d in graph.edges(keys=True, data=True))
    else:
        iterator = ((u, v, None, d) for u, v, d in graph.edges(data=True))
    for u, v, key, data in iterator:
        row = dict(data)
        row["u"], row["v"] = u, v
        if key is not None:
            row["key"] = key
        geom = row.get("geometry")
        if geom is None:
            geom = LineString([positions[u], positions[v]])
        elif not graph.is_directed():
            # undirected graphs may report (v, u); keep geometry oriented u -> v
            start = geom.coords[0]
            if positions.get(u) is not None and start != positions[u] and geom.coords[-1] == positions[u]:
                geom = shapely.reverse(geom)
        row["geometry"] = geom
        edge_rows.append(row)
    if edge_rows:
        edges = gpd.GeoDataFrame(edge_rows, geometry="geometry", crs=crs)
    else:
        edges = gpd.GeoDataFrame({"u": [], "v": []}, geometry=[], crs=crs)
    return nodes, edges


def to_compact_graph(edges: gpd.GeoDataFrame, weight: str | None = "length", directed: bool = False,
                     nodes=None) -> CompactGraph:
    """
    Build the integer graph used by the shortest-path backend.

    Parameters
    ----------
    edges : GeoDataFrame
    weight : str or None
        Column used as weight (geometry length when ``None`` / ``"length"``
        without a ``length`` column).
    directed : bool
        Treat each row as the arc ``u -> v``.
    nodes : iterable, optional
        Extra node ids to include.
    """
    validate_edges(edges)
    return build_compact_graph(edges["u"].to_numpy(), edges["v"].to_numpy(), edge_weights(edges, weight),
                               directed=directed, nodes=nodes)
