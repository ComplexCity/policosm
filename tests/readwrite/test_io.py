import numpy as np
import pandas as pd
import pytest

from policosm.geoNetworks.convert import nodes_from_edges
from policosm.readwrite.io import decode_nested_columns, encode_nested_columns, read_network, write_network


@pytest.fixture
def network(grid_edges):
    edges = grid_edges.copy()
    edges["path"] = [[int(u), int(v)] for u, v in zip(edges.u, edges.v)]
    edges["path"] = edges["path"].astype(object)
    return edges, nodes_from_edges(edges)


def test_encode_decode_roundtrip(network):
    edges, _ = network
    edges = edges.assign(meta=[{"a": np.int64(1)}] + [None] * (len(edges) - 1),
                         arr=[np.array([1.5, 2.0])] * len(edges))
    encoded = encode_nested_columns(edges)
    assert {"path__json", "meta__json", "arr__json"} <= set(encoded.columns)
    assert "path" not in encoded.columns and encoded.geometry.name == "geometry"
    decoded = decode_nested_columns(encoded)
    assert decoded["path"].iloc[0] == [1000, 1001]
    assert decoded["meta"].iloc[0] == {"a": 1} and decoded["meta"].iloc[1] is None
    assert decoded["arr"].iloc[3] == [1.5, 2.0]


@pytest.mark.parametrize("suffix", [".gpkg", ".parquet", ".geojson", ".pkl"])
def test_round_trip_with_nodes(tmp_path, network, suffix):
    edges, nodes = network
    path = tmp_path / f"net{suffix}"
    written = write_network(edges, path, nodes)
    assert written[0] == path and all(p.exists() for p in written)
    assert len(written) == (2 if suffix in (".parquet", ".geojson") else 1)
    edges2, nodes2 = read_network(path)
    assert len(edges2) == len(edges) and len(nodes2) == len(nodes)
    assert edges2.index.name == "edge_id"
    assert list(edges2.loc[0, "path"]) == [1000, 1001]
    assert edges2.crs.equals(edges.crs)
    assert edges2.geometry.length.sum() == pytest.approx(2400.0)
    assert nodes2.loc[1005, "x"] == 100.0


@pytest.mark.parametrize("suffix", [".shp"])
def test_edges_only_formats(tmp_path, network, suffix):
    edges, nodes = network
    path = tmp_path / f"net{suffix}"
    assert write_network(edges.drop(columns="path"), path, nodes) == [path]
    edges2, nodes2 = read_network(path)
    assert nodes2 is None and len(edges2) == len(edges)
    assert edges2.geometry.length.sum() == pytest.approx(2400.0)


def test_parquet_without_nodes_and_gpkg_overwrite(tmp_path, network):
    edges, nodes = network
    write_network(edges, tmp_path / "a.parquet")
    assert read_network(tmp_path / "a.parquet")[1] is None
    gpkg = tmp_path / "a.gpkg"
    write_network(edges, gpkg, nodes)
    write_network(edges.iloc[:3], gpkg)  # overwrite replaces the file
    edges2, nodes2 = read_network(gpkg)
    assert len(edges2) == 3 and nodes2 is None


def test_graphml_round_trip(tmp_path, network):
    edges, nodes = network
    path = tmp_path / "net.graphml"
    write_network(edges, path, nodes)
    edges2, nodes2 = read_network(path)
    assert len(edges2) == 24 and len(nodes2) == 16
    assert edges2.index.name == "edge_id" and sorted(edges2.index) == list(range(24))
    assert pd.api.types.is_integer_dtype(edges2.u)
    assert edges2.loc[0, "path"] == [1000, 1001]
    assert edges2.geometry.length.sum() == pytest.approx(2400.0)
    assert edges2.crs is not None and edges2.crs.equals(edges.crs)
    assert 1005 in nodes2.index


def test_graphml_keeps_direction(tmp_path, network):
    edges, nodes = network
    edges = edges.copy()
    # reverse half of the edges: u -> v must come back as written, geometry from u to v
    flip = edges.index % 2 == 0
    edges.loc[flip, ["u", "v"]] = edges.loc[flip, ["v", "u"]].to_numpy()
    edges.loc[flip, "geometry"] = edges.loc[flip, "geometry"].reverse()
    path = tmp_path / "directed.graphml"
    write_network(edges, path, nodes)
    edges2, _ = read_network(path)
    edges2 = edges2.loc[edges.index]
    assert (edges2.u.to_numpy() == edges.u.to_numpy()).all() and (edges2.v.to_numpy() == edges.v.to_numpy()).all()
    assert all(a.equals(b) for a, b in zip(edges2.geometry, edges.geometry))


def test_errors(tmp_path, network):
    edges, _ = network
    with pytest.raises(ValueError):
        write_network(edges, tmp_path / "net.csv")
    with pytest.raises(FileNotFoundError):
        read_network(tmp_path / "missing.gpkg")


def test_decode_accepts_lists_from_recent_gdal():
    import numpy as np
    import pandas as pd

    from policosm.readwrite.io import decode_nested_columns

    df = pd.DataFrame({"path__json": ['[1, 2]', [3, 4], np.array([5, 6]), {"a": 1}, None]})
    assert decode_nested_columns(df)["path"].tolist() == [[1, 2], [3, 4], [5, 6], {"a": 1}, None]
