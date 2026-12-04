import math

import networkx as nx
import numpy as np
import pytest

from policosm.geoNetworks import space_syntax as ss


@pytest.fixture
def straight5(make_edges):
    # 5 aligned segments: dual graph is a path of 5 nodes
    return make_edges([(i, i + 1, [(i * 10, 0), ((i + 1) * 10, 0)]) for i in range(5)])


@pytest.fixture
def ell(make_edges):
    # 1(0,0) -> 2(10,0) -> 3(10,10): right angle at node 2
    return make_edges([(1, 2, [(0, 0), (10, 0)]), (2, 3, [(10, 0), (10, 10)])])


def test_deflection_angle():
    assert ss.deflection_angle(np.array([1, 0]), np.array([-1, 0])) == pytest.approx(0)
    assert ss.deflection_angle(np.array([1, 0]), np.array([0, 1])) == pytest.approx(90)
    assert ss.deflection_angle(np.array([1, 0]), np.array([1, 0])) == pytest.approx(180)
    assert ss.deflection_angle(np.array([0, 0]), np.array([1, 0])) == 0.0


def test_dual_graph(straight5, ell, grid_edges, make_edges):
    d = ss.dual_graph(straight5)
    assert sorted(d.edges()) == [(0, 1), (1, 2), (2, 3), (3, 4)]
    assert all(data["angle"] == pytest.approx(0) for *_, data in d.edges(data=True))
    assert d.nodes[0]["length"] == 10 and d.nodes[0]["x"] == 5
    e = ss.dual_graph(ell)
    assert e[0][1]["angle"] == pytest.approx(90) and e[0][1]["angular"] == pytest.approx(1)
    g = ss.dual_graph(grid_edges)
    assert g.number_of_nodes() == 24
    # inner node 1005 connects 4 segments: 6 links, 2 straight and 4 at 90 degrees
    # parallel segments sharing both ends keep the smallest angle; repeated vertices are skipped
    par = make_edges([(1, 2, [(0, 0), (0, 0), (10, 0)]), (2, 1, [(10, 0), (5, 5), (0, 0)])])
    pg = ss.dual_graph(par)
    assert pg.number_of_edges() == 1 and pg[0][1]["angle"] == pytest.approx(135)
    loop = make_edges([(1, 1, [(0, 0), (10, 0), (10, 10), (0, 0)]), (1, 2, [(0, 0), (-10, 0)])])
    assert ss.dual_graph(loop).number_of_edges() == 1
    degenerate = make_edges([(1, 2, [(0, 0), (0, 0)]), (2, 3, [(0, 0), (1, 0)])])
    assert ss.dual_graph(degenerate)[0][1]["angle"] == 0.0


def test_mean_depth_and_integration(straight5):
    md = ss.mean_depth(straight5)
    assert md[2] == pytest.approx(6 / 4) and md[0] == pytest.approx(10 / 4)
    k = 5
    d5 = 2 * (k * (math.log2((k + 2) / 3) - 1) + 1) / ((k - 1) * (k - 2))
    integ = ss.integration(straight5)
    assert integ[2] == pytest.approx(1 / ((2 * (1.5 - 1) / 3) / d5))
    assert integ[2] > integ[0]
    local = ss.integration(straight5, radius=1)
    # within one step the centre sees 3 segments at depth 1: RA = 0
    assert math.isinf(local[2]) and math.isnan(local[0])  # end segment sees only 2 segments
    assert math.isnan(ss.integration(straight5.iloc[:2])[0])
    assert ss.mean_depth(straight5, radius=1)[2] == 1.0
    assert math.isnan(ss.mean_depth(straight5.iloc[:1])[0])
    ang = ss.mean_depth(straight5, weight="angular")
    assert ang[2] == 0.0


def test_angular_measures(ell, straight5):
    nain = ss.angular_integration(ell)
    assert nain[0] == pytest.approx(2 ** 1.2 / 1.0)
    assert math.isnan(ss.angular_integration(straight5)[0])  # all straight: zero angular depth
    assert math.isnan(ss.angular_integration(ell, radius=0.5)[0])  # the turn is beyond the radius
    ch = ss.choice(straight5)
    assert ch[2] == 4.0 and ch[0] == 0.0 and ch.name == "choice"
    ach = ss.choice(straight5, angular=True)
    assert ach.name == "angular_choice" and ach[2] >= 1.0
    nach = ss.normalized_choice(ell)
    assert nach[0] == pytest.approx(0.0)


def test_works_on_any_graph():
    g = nx.path_graph(5)
    nx.set_edge_attributes(g, 1.0, "angular")
    assert ss.integration(g)[2] > ss.integration(g)[0]
    assert ss.normalized_choice(g)[2] == pytest.approx(math.log(5) / math.log(6 + 3))


def test_requires_projected(straight5):
    with pytest.raises(ValueError):
        ss.dual_graph(straight5.to_crs(4326))
