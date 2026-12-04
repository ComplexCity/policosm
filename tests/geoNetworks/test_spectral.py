import networkx as nx
import numpy as np
import pytest

from policosm.geoNetworks import spectral as s
from policosm.geoNetworks.convert import gdf_to_nx


@pytest.fixture
def path_edges(make_edges):
    return make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (200, 0)])])


def test_adjacency_undirected_and_directed(path_edges):
    a, ids = s.adjacency(path_edges)
    assert ids.tolist() == [1, 2, 3]
    assert a.toarray().tolist() == [[0, 1, 0], [1, 0, 1], [0, 1, 0]]
    d, _ = s.adjacency(path_edges, directed=True)
    assert d.toarray().tolist() == [[0, 1, 0], [0, 0, 1], [0, 0, 0]]
    w, _ = s.adjacency(path_edges, weight="length")
    assert w[0, 1] == 100.0
    ms, _ = s.adjacency(path_edges, weight="max_speed")
    assert ms[1, 2] == 30.0
    with pytest.raises(KeyError):
        s.adjacency(path_edges, weight="time")


def test_adjacency_nodelist_parallel_and_loops(make_edges, path_edges):
    a, ids = s.adjacency(path_edges, nodelist=[3, 2, 9])
    assert ids.tolist() == [3, 2, 9]
    assert a.toarray().tolist() == [[0, 1, 0], [1, 0, 0], [0, 0, 0]]
    with pytest.raises(ValueError):
        s.adjacency(path_edges, nodelist=[1, 1])
    edges = make_edges([(1, 2, [(0, 0), (1, 0)]), (2, 1, [(1, 0), (0, 0)]), (1, 1, [(0, 0), (0, 1), (1, 1), (0, 0)])])
    a2, _ = s.adjacency(edges)
    ref = nx.to_scipy_sparse_array(gdf_to_nx(edges), nodelist=[1, 2], weight=None).toarray()
    assert a2.toarray().tolist() == ref.tolist() == [[1, 2], [2, 0]]
    empty, ids = s.adjacency(path_edges.iloc[0:0])
    assert empty.shape == (0, 0) and len(ids) == 0


def test_laplacian_and_spectrum(path_edges, grid_edges):
    lap, _ = s.laplacian(path_edges)
    assert lap.toarray().tolist() == [[1, -1, 0], [-1, 2, -1], [0, -1, 1]]
    np.testing.assert_allclose(s.laplacian_spectrum(path_edges), [0, 1, 3], atol=1e-10)
    np.testing.assert_allclose(s.laplacian_spectrum(path_edges, k=2), [0, 1], atol=1e-10)
    ref = nx.normalized_laplacian_spectrum(nx.Graph(gdf_to_nx(grid_edges)))
    np.testing.assert_allclose(s.laplacian_spectrum(grid_edges, normalized=True), np.sort(ref), atol=1e-10)
    np.testing.assert_allclose(s.adjacency_spectrum(path_edges), [np.sqrt(2), 0, -np.sqrt(2)], atol=1e-10)
    np.testing.assert_allclose(s.adjacency_spectrum(path_edges, k=1), [np.sqrt(2)])
    with pytest.raises(ValueError):
        s.laplacian_spectrum(path_edges, k=5)
    assert len(s.laplacian_spectrum(path_edges.iloc[0:0])) == 0
    loop = path_edges.copy()
    loop.loc[len(loop)] = loop.iloc[0]
    loop.loc[len(loop) - 1, ["u", "v"]] = [1, 1]
    np.testing.assert_allclose(s.laplacian_spectrum(loop), [0, 1, 3], atol=1e-10)


def test_large_graph_uses_sparse_solver(make_grid):
    edges = make_grid(21, 10.0)  # 441 nodes > DENSE_LIMIT
    sparse_vals = s.laplacian_spectrum(edges, k=3)
    lap, _ = s.laplacian(edges)
    dense = np.sort(np.linalg.eigvalsh(lap.toarray()))[:3]
    np.testing.assert_allclose(sparse_vals, dense, atol=1e-6)
    top = s.adjacency_spectrum(edges, k=2)
    a, _ = s.adjacency(edges)
    dense_top = np.sort(np.linalg.eigvalsh(a.toarray()))[::-1][:2]
    np.testing.assert_allclose(top, dense_top, atol=1e-6)
    assert s.algebraic_connectivity(edges) == pytest.approx(dense[1], abs=1e-6)


def test_algebraic_connectivity_and_gap(path_edges, grid_edges, make_edges):
    assert s.algebraic_connectivity(path_edges) == pytest.approx(1.0)
    ref = nx.algebraic_connectivity(nx.Graph(gdf_to_nx(grid_edges)), method="lanczos")
    assert s.algebraic_connectivity(grid_edges) == pytest.approx(ref, rel=1e-6)
    disconnected = make_edges([(1, 2, [(0, 0), (1, 0)]), (3, 4, [(5, 0), (6, 0)])])
    assert s.algebraic_connectivity(disconnected) == 0.0
    assert np.isnan(s.algebraic_connectivity(path_edges.iloc[0:0]))
    assert s.spectral_gap(path_edges) == pytest.approx(np.sqrt(2))
    assert np.isnan(s.spectral_gap(path_edges.iloc[0:0]))


def test_write_read_adjm(tmp_path, path_edges):
    m, n = tmp_path / "a.npz", tmp_path / "nodes.csv"
    s.write_adjm(path_edges, m, n, weight="length")
    back = s.read_adjm(m, n)
    assert len(back) == 2 and back.crs == path_edges.crs
    assert sorted(zip(back.u, back.v)) == [(1, 2), (2, 3)]
    assert back["weight"].tolist() == [100.0, 100.0] and back.length.sum() == 200.0
    s.write_adjm(path_edges.set_crs(None, allow_override=True), m, n, directed=True)
    back2 = s.read_adjm(m, n, weight="count")
    assert back2.crs is None and back2["count"].tolist() == [1.0, 1.0]


def test_readwrite_module_reexports(tmp_path, path_edges):
    from policosm.readwrite import adjacency_matrix

    adjacency_matrix.write_adjm(path_edges, tmp_path / "m.npz", tmp_path / "n.csv")
    assert len(adjacency_matrix.read_adjm(tmp_path / "m.npz", tmp_path / "n.csv")) == 2
