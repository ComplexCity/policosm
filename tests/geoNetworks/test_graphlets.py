import itertools

import networkx as nx
import pytest

from policosm.geoNetworks.graphlets import graphlet_profile, induced_star_counts, square_counts


def test_grid_profile(grid_edges):
    p = graphlet_profile(grid_edges)
    assert p.index.name == "node_id" and len(p) == 16
    assert p.loc[1000].to_dict() == {"degree": 2, "triangles": 0, "squares": 1, "paths2": 1, "stars3": 0, "stars4": 0}
    assert p.loc[1005].to_dict() == {"degree": 4, "triangles": 0, "squares": 4, "paths2": 6, "stars3": 4, "stars4": 1}
    assert p.loc[1001].to_dict() == {"degree": 3, "triangles": 0, "squares": 2, "paths2": 3, "stars3": 1, "stars4": 0}


def test_complete_graph_counts():
    k4 = nx.complete_graph(4)
    p = graphlet_profile(k4)
    assert (p["triangles"] == 3).all() and (p["squares"] == 3).all()
    assert (p["paths2"] == 0).all() and (p["stars3"] == 0).all()


def test_squares_match_square_clustering_numerator():
    g = nx.grid_2d_graph(5, 5)
    squares = square_counts(g)
    assert squares[(2, 2)] == 4 and squares[(0, 0)] == 1


def test_self_loops_and_parallel_edges_ignored(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (1, 0)]), (1, 2, [(0, 0), (0, 1), (1, 0)]),
                        (2, 2, [(1, 0), (2, 0), (2, 1), (1, 0)])])
    p = graphlet_profile(edges)
    assert p.loc[2, "degree"] == 1 and p.loc[1, "paths2"] == 0


def test_star_counts_brute_force():
    g = nx.gnm_random_graph(25, 60, seed=3)
    stars = induced_star_counts(g, 3)
    for node in g:
        expected = sum(1 for s in itertools.combinations(g[node], 3)
                       if not any(g.has_edge(a, b) for a, b in itertools.combinations(s, 2)))
        assert stars[node] == expected
    with pytest.raises(ValueError):
        induced_star_counts(g, 1)
