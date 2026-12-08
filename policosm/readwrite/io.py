"""
Read and write policosm networks (edge table + node table).

The format is chosen from the file extension:

==============  ============================================================
``.gpkg``       one GeoPackage with two layers, ``edges`` and ``nodes``
``.parquet``    GeoParquet, nodes in ``<stem>_nodes.parquet`` (needs pyarrow)
``.geojson``    GeoJSON (``.json`` too), nodes in ``<stem>_nodes.geojson``
``.shp``        edges only (column names truncated to 10 characters by GDAL)
``.graphml``    networkx GraphML; geometries stored as WKT strings
``.pkl``        pickle of ``(edges, nodes)``
==============  ============================================================

List/dict cells (such as the ``path`` column produced by simplification)
are not supported by most GIS formats: they are stored as JSON strings in
columns suffixed ``__json`` and decoded transparently by
:func:`read_network`.
"""

from __future__ import annotations

import json
import pickle
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import shapely

__all__ = ["write_network", "read_network", "nodes_path", "encode_nested_columns", "decode_nested_columns"]

_JSON_SUFFIX = "__json"
_FORMATS = {".gpkg", ".parquet", ".geojson", ".json", ".shp", ".graphml", ".pkl", ".pickle"}


def _to_jsonable(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    return value


def encode_nested_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Copy of *df* where list/tuple/dict/array columns become JSON strings in ``<name>__json`` columns."""
    out = df.copy()
    geometry_name = df.geometry.name if isinstance(df, gpd.GeoDataFrame) else None
    for col in df.columns:
        if col == geometry_name or df[col].dtype != object:
            continue
        nested = df[col].map(lambda x: isinstance(x, (list, tuple, dict, np.ndarray)))
        if nested.any():
            out[col + _JSON_SUFFIX] = df[col].map(lambda x: None if x is None or (isinstance(x, float) and np.isnan(x))
                                                  else json.dumps(_to_jsonable(x)))
            out = out.drop(columns=col)
    return out


def _from_json(value):
    """A JSON string written by :func:`encode_nested_columns`; recent GDAL may already return it as a list."""
    if isinstance(value, str):
        return json.loads(value)
    if isinstance(value, (list, tuple, np.ndarray)):
        return _to_jsonable(list(value))
    if isinstance(value, dict):
        return value
    return None


def decode_nested_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Inverse of :func:`encode_nested_columns`."""
    out = df.copy()
    for col in [c for c in df.columns if isinstance(c, str) and c.endswith(_JSON_SUFFIX)]:
        out[col[: -len(_JSON_SUFFIX)]] = df[col].map(_from_json)
        out = out.drop(columns=col)
    return out


def _check_format(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix not in _FORMATS:
        raise ValueError(f"unsupported network format {suffix!r}; use one of {sorted(_FORMATS)}")
    return suffix


def nodes_path(path: str | Path) -> Path:
    """Side-car file holding the node table for ``.parquet`` / ``.geojson`` networks."""
    path = Path(path)
    return path.with_name(f"{path.stem}_nodes{path.suffix}")


def write_network(edges: gpd.GeoDataFrame, path: str | Path, nodes: gpd.GeoDataFrame | None = None) -> list[Path]:
    """
    Write a network to *path* (format from the extension, see module docs).

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table; its index is written as a regular column.
    path : str or Path
    nodes : GeoDataFrame, optional
        Node table.  Not written for Shapefiles (edges only); computed from
        the edges for GraphML when omitted.

    Returns
    -------
    list of Path
        The files written.
    """
    path = Path(path)
    suffix = _check_format(path)
    if suffix in (".pkl", ".pickle"):
        with open(path, "wb") as handle:
            pickle.dump((edges, nodes), handle, protocol=pickle.HIGHEST_PROTOCOL)
        return [path]
    if suffix == ".graphml":
        from policosm.geoNetworks.convert import gdf_to_nx

        graph = gdf_to_nx(edges, nodes=nodes, directed=True, multigraph=True)  # keeps u -> v
        _write_graphml(graph, path, edges.crs, edges.index.name or "edge_id")
        return [path]
    edges_out = encode_nested_columns(edges.reset_index())
    nodes_out = encode_nested_columns(nodes.reset_index()) if nodes is not None else None
    written = [path]
    if suffix == ".parquet":
        edges_out.to_parquet(path)
        if nodes_out is not None:
            nodes_out.to_parquet(nodes_path(path))
            written.append(nodes_path(path))
    elif suffix == ".gpkg":
        if path.exists():
            path.unlink()
        edges_out.to_file(path, layer="edges", driver="GPKG")
        if nodes_out is not None:
            nodes_out.to_file(path, layer="nodes", driver="GPKG")
    elif suffix in (".geojson", ".json"):
        edges_out.to_file(path, driver="GeoJSON")
        if nodes_out is not None:
            nodes_out.to_file(nodes_path(path), driver="GeoJSON")
            written.append(nodes_path(path))
    else:  # .shp
        edges_out.to_file(path, driver="ESRI Shapefile")
    return written


def _write_graphml(graph: nx.Graph, path: Path, crs, index_name: str) -> None:
    clean = graph.__class__()
    clean.graph["crs"] = crs.to_string() if crs is not None else ""
    clean.graph["edge_index_name"] = str(index_name)
    for node, data in graph.nodes(data=True):
        clean.add_node(node, **{k: _graphml_value(v) for k, v in data.items() if v is not None})
    for u, v, key, data in graph.edges(keys=True, data=True):
        clean.add_edge(u, v, key=key, **{k: _graphml_value(val) for k, val in data.items() if val is not None})
    nx.write_graphml(clean, path)


def _graphml_value(value):
    if isinstance(value, shapely.Geometry):
        return value.wkt
    if isinstance(value, (list, tuple, dict, np.ndarray)):
        return json.dumps(_to_jsonable(value))
    if isinstance(value, np.generic):
        return value.item()
    return value


def read_network(path: str | Path) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame | None]:
    """
    Read a network written by :func:`write_network`.

    Returns
    -------
    (edges, nodes)
        ``nodes`` is ``None`` when the file holds no node table.  The edge
        index is restored when it was written (``edge_id``/``osm_id``...).
    """
    path = Path(path)
    suffix = _check_format(path)
    if not path.exists():
        raise FileNotFoundError(path)
    if suffix in (".pkl", ".pickle"):
        with open(path, "rb") as handle:
            return pickle.load(handle)
    if suffix == ".graphml":
        return _read_graphml(path)
    nodes = None
    if suffix == ".parquet":
        edges = gpd.read_parquet(path)
        if nodes_path(path).exists():
            nodes = gpd.read_parquet(nodes_path(path))
    elif suffix == ".gpkg":
        import pyogrio

        layers = {name for name, _ in pyogrio.list_layers(path)}
        edges = gpd.read_file(path, layer="edges")
        if "nodes" in layers:
            nodes = gpd.read_file(path, layer="nodes")
    elif suffix in (".geojson", ".json"):
        # GDAL would type JSON-array strings as IntegerList and pyogrio would then drop them
        edges = gpd.read_file(path, ARRAY_AS_STRING="YES")
        if nodes_path(path).exists():
            nodes = gpd.read_file(nodes_path(path), ARRAY_AS_STRING="YES")
    else:
        edges = gpd.read_file(path)
    edges = _restore_index(decode_nested_columns(edges), ("edge_id", "osm_id", "index"))
    if nodes is not None:
        nodes = _restore_index(decode_nested_columns(nodes), ("node_id", "osm_id", "index"))
    return edges, nodes


def _restore_index(df, candidates):
    for name in candidates:
        if name in df.columns and df[name].is_unique:
            return df.set_index(name)
    return df


def _read_graphml(path: Path):
    from policosm.geoNetworks.convert import nx_to_gdf

    graph = nx.read_graphml(path, force_multigraph=True)
    crs = graph.graph.get("crs") or None
    for _, _, data in graph.edges(data=True):
        for key, value in list(data.items()):
            if key == "geometry" and isinstance(value, str):
                data[key] = shapely.from_wkt(value)
            elif isinstance(value, str) and value[:1] in "[{":
                try:
                    data[key] = json.loads(value)
                except json.JSONDecodeError:
                    pass
    nodes, edges = nx_to_gdf(graph, crs=crs)
    # GraphML stores node ids as strings: restore integers when possible
    for frame, cols in ((edges, ("u", "v")), (nodes, ())):
        for col in cols:
            frame[col] = _maybe_int(frame[col])
    nodes.index = _maybe_int(pd.Series(nodes.index)).to_numpy()
    nodes.index.name = "node_id"
    index_name = graph.graph.get("edge_index_name", "edge_id")
    if "key" in edges.columns:
        edges = edges.drop(columns=[index_name], errors="ignore").rename(columns={"key": index_name})
        edges[index_name] = _maybe_int(edges[index_name])
        if edges[index_name].is_unique:
            edges = edges.set_index(index_name)
    return edges, nodes


def _maybe_int(series: pd.Series) -> pd.Series:
    try:
        converted = pd.to_numeric(series)
    except (ValueError, TypeError):
        return series
    if pd.api.types.is_integer_dtype(converted):
        return converted
    return series
