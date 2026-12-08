import pytest
from shapely.geometry import LineString, Polygon, box

from policosm.geoNetworks.clean import (
    clean_network,
    component_labels,
    largest_component,
    remove_duplicates,
    remove_invalid,
    remove_self_loops,
)
from policosm.geoNetworks.filter import (
    clip_network,
    filter_by_attribute,
    filter_by_level,
    filter_by_mode,
)


@pytest.fixture
def messy(make_edges):
    return make_edges([
        (1, 2, [(0, 0), (10, 0)]),
        (2, 1, [(10, 0), (0, 0)]),          # duplicate when undirected
        (1, 2, [(0, 0), (5, 5), (10, 0)]),  # parallel edge, different geometry
        (3, 3, [(20, 0), (21, 1), (20, 0)]),  # self loop
        (2, 3, [(10, 0), (20, 0)]),
        (7, 8, [(100, 100), (110, 100)]),    # separate component
    ])


# ------------------------------------------------------------------ clean

def test_remove_invalid(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (1, 0)]), (2, 3, [(1, 0), (2, 0)]), (3, 4, [(2, 0), (3, 0)])])
    edges.loc[edges.index[1], "geometry"] = None
    edges.loc[edges.index[2], "u"] = None
    assert list(remove_invalid(edges).index) == [0]


def test_remove_invalid_empty_geometry(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (1, 0)])])
    edges.loc[0, "geometry"] = LineString()
    assert len(remove_invalid(edges)) == 0


def test_remove_self_loops(messy):
    assert 3 not in remove_self_loops(messy).query("u == v").u.tolist()
    assert len(remove_self_loops(messy)) == 5


def test_remove_duplicates_undirected_and_directed(messy):
    assert len(remove_duplicates(messy)) == 5
    assert len(remove_duplicates(messy, directed=True)) == 6


def test_remove_duplicates_without_geometry_keeps_shortest(messy):
    out = remove_duplicates(messy, geometry=False)
    pair = out[(out.u.isin([1, 2])) & (out.v.isin([1, 2]))]
    assert len(pair) == 1 and pair.length.iloc[0] == 10.0
    assert len(remove_duplicates(messy.iloc[0:0])) == 0


def test_component_labels(messy):
    labels = component_labels(messy)
    assert labels[1] == labels[2] == labels[3] == 0
    assert labels[7] == labels[8] == 1
    assert len(component_labels(messy.iloc[0:0])) == 0


def test_largest_component(messy, make_edges):
    out = largest_component(messy)
    assert not out.u.isin([7, 8]).any()
    # strongly connected: one-way chain 1->2->3 plus a two-way pair 3<->4
    one_way = make_edges([(1, 2, [(0, 0), (1, 0)]), (2, 3, [(1, 0), (2, 0)]),
                          (3, 4, [(2, 0), (3, 0)]), (4, 3, [(3, 0), (2, 0)])])
    strong = largest_component(one_way, directed=True, strong=True)
    assert sorted(zip(strong.u, strong.v)) == [(3, 4), (4, 3)]
    assert len(largest_component(one_way, directed=True)) == 4
    assert len(largest_component(one_way.iloc[0:0])) == 0


def test_clean_network(messy):
    out = clean_network(messy, keep_largest_component=True)
    assert sorted(zip(out.u, out.v)) == [(1, 2), (1, 2), (2, 3)]
    assert len(messy) == 6  # input untouched
    assert len(clean_network(messy, remove_loops=False, drop_duplicates=False)) == 6


# ------------------------------------------------------------------ filter

def test_filter_by_mode(grid_edges):
    edges = grid_edges.copy()
    edges.loc[edges.index[:5], "motorcar"] = False
    edges.loc[edges.index[:3], "bicycle_safety"] = 3
    assert len(filter_by_mode(edges, "motorcar")) == 19
    assert len(filter_by_mode(edges, "bicycle", min_safety=2)) == 3
    with pytest.raises(ValueError):
        filter_by_mode(edges, "plane")
    with pytest.raises(KeyError):
        filter_by_mode(edges.drop(columns="foot"), "foot")
    with pytest.raises(KeyError):
        filter_by_mode(edges.drop(columns="foot_safety"), "foot", min_safety=1)


def test_filter_by_mode_handles_missing_values(grid_edges):
    edges = grid_edges.copy()
    edges["foot"] = edges["foot"].astype(object)
    edges.loc[edges.index[0], "foot"] = None
    assert len(filter_by_mode(edges, "foot")) == 23


def test_filter_by_attribute(grid_edges):
    edges = grid_edges.copy()
    edges.loc[edges.index[:4], "highway"] = "primary"
    edges.loc[edges.index[:4], "lanes"] = 4
    assert len(filter_by_attribute(edges, "highway", ["primary"])) == 4
    assert len(filter_by_attribute(edges, "highway", ["primary"], exclude=True)) == 20
    assert len(filter_by_attribute(edges, "lanes", min=3)) == 4
    assert len(filter_by_attribute(edges, "lanes", max=3)) == 20
    assert len(filter_by_attribute(edges, "lanes", values=[2, 4], min=3, max=5)) == 4
    with pytest.raises(KeyError):
        filter_by_attribute(edges, "colour", ["red"])
    with pytest.raises(ValueError):
        filter_by_attribute(edges, "lanes")


def test_filter_by_level(grid_edges):
    edges = grid_edges.copy()
    edges.loc[edges.index[:6], "level"] = 8
    assert len(filter_by_level(edges, 0, 6)) == 18
    assert len(filter_by_level(edges, min_level=7)) == 6
    with pytest.raises(ValueError):
        filter_by_level(edges, 5, 2)


def test_clip_network_bbox_any_corner_order(grid_edges):
    # bbox around the lower-left 2x2 block: nodes x,y in [0, 100]
    inside = clip_network(grid_edges, (150, 150, -1, -1), keep_partial=False)
    assert len(inside) == 4
    partial = clip_network(grid_edges, [-1, -1, 150, 150])
    assert len(partial) == 8  # plus the 4 edges leaving the box
    cut = clip_network(grid_edges, (-1, -1, 150, 150), cut=True)
    assert cut.length.sum() == pytest.approx(4 * 100 + 4 * 50)


def test_clip_network_polygon_and_errors(grid_edges):
    triangle = Polygon([(-1, -1), (301, -1), (-1, 301)])
    assert len(clip_network(grid_edges, triangle, keep_partial=False)) == 12
    assert len(clip_network(grid_edges, box(1000, 1000, 2000, 2000))) == 0
    with pytest.raises(ValueError):
        clip_network(grid_edges, (0, 0, 1))
    with pytest.raises(TypeError):
        clip_network(grid_edges, "everywhere")
