import networkx as nx
import numpy as np
import pytest

from policosm import _backend
from policosm._backend import build_compact_graph, connected_components, resolve_backend, shortest_distances


def test_resolve_backend():
    assert resolve_backend("scipy") == "scipy"
    assert resolve_backend("auto") in ("scipy", "graph_tool")
    with pytest.raises(ValueError):
        resolve_backend("igraph")
    if not _backend.HAS_GRAPH_TOOL:
        with pytest.raises(ImportError):
            resolve_backend("graph_tool")


def test_parallel_edges_keep_minimum():
    g = build_compact_graph([1, 1], [2, 2], [5.0, 3.0], directed=True)
    assert g.n == 2
    assert g.matrix[g.position[1], g.position[2]] == 3.0
    assert g.matrix[g.position[2], g.position[1]] == 0  # directed: no reverse arc
    assert g.matrix.nnz == 1


def test_undirected_is_symmetric_and_zero_weights_are_edges():
    g = build_compact_graph(["a", "b"], ["b", "c"], [0.0, 2.0], directed=False)
    d = shortest_distances(g, [g.position["c"]], backend="scipy")
    assert list(d[g.index_of(["a", "b", "c"])]) == [2.0, 2.0, 0.0]


def test_invalid_weights():
    with pytest.raises(ValueError):
        build_compact_graph([1], [2], [-1.0], directed=False)
    with pytest.raises(ValueError):
        build_compact_graph([1], [2], [np.nan], directed=False)
    with pytest.raises(ValueError):
        build_compact_graph([1, 2], [2], [1.0], directed=False)


def test_isolated_extra_nodes():
    g = build_compact_graph([1], [2], [1.0], directed=False, nodes=[3])
    d = shortest_distances(g, [g.position[1]])
    assert np.isinf(d[g.position[3]])


def test_multi_source_with_offsets_and_cutoff():
    # path 0 - 1 - 2 - 3 - 4 with unit weights
    g = build_compact_graph([0, 1, 2, 3], [1, 2, 3, 4], [1.0] * 4, directed=False)
    d, pred = shortest_distances(g, g.index_of([0, 4]), offsets=[0.0, 0.5], cutoff=1.6,
                                 return_predecessors=True)
    expected = {0: 0.0, 1: 1.0, 2: np.inf, 3: 1.5, 4: 0.5}
    for node, value in expected.items():
        assert d[g.position[node]] == value
    assert pred[g.position[0]] == -1 and pred[g.position[4]] == -1
    assert pred[g.position[1]] == g.position[0]
    assert pred[g.position[2]] == -1  # beyond cutoff


def test_duplicate_source_keeps_smallest_offset():
    g = build_compact_graph([0], [1], [1.0], directed=True)
    d = shortest_distances(g, [0, 0], offsets=[3.0, 1.0])
    assert d[1] == 2.0


def test_matches_networkx_on_random_graph():
    rng = np.random.default_rng(0)
    graph = nx.gnm_random_graph(60, 200, seed=1, directed=True)
    u, v = zip(*graph.edges())
    w = rng.uniform(1, 10, len(u))
    nx.set_edge_attributes(graph, dict(zip(graph.edges(), w)), "w")
    g = build_compact_graph(u, v, w, directed=True, nodes=list(graph.nodes))
    d = shortest_distances(g, [g.position[0]])
    ref = nx.single_source_dijkstra_path_length(graph, 0, weight="w")
    for node in graph.nodes:
        assert d[g.position[node]] == pytest.approx(ref.get(node, np.inf))


def test_empty_inputs():
    g = build_compact_graph([], [], [], directed=False)
    assert g.n == 0
    assert len(shortest_distances(g, [])) == 0
    with pytest.raises(ValueError):
        shortest_distances(build_compact_graph([0], [1], [1.0], directed=False), [0], offsets=[1.0, 2.0])


def test_connected_components():
    g = build_compact_graph([1, 2, 10], [2, 3, 11], [1.0] * 3, directed=True)
    n, labels = connected_components(g)
    assert n == 2
    n_strong, _ = connected_components(g, strong=True)
    assert n_strong == 5


@pytest.mark.skipif(not _backend.HAS_GRAPH_TOOL, reason="graph_tool not installed")
def test_graph_tool_matches_scipy():  # pragma: no cover
    g = build_compact_graph([0, 1, 2, 3], [1, 2, 3, 4], [1.0, 2.0, 3.0, 4.0], directed=False)
    a = shortest_distances(g, [0], cutoff=6.5, backend="scipy")
    b = shortest_distances(g, [0], cutoff=6.5, backend="graph_tool")
    np.testing.assert_allclose(a, b)
