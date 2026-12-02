import geopandas as gpd
import networkx as nx
import numpy as np
import pytest
from shapely.geometry import LineString

from policosm.geoNetworks.convert import (
    edge_weights,
    gdf_to_nx,
    nodes_from_edges,
    nx_to_gdf,
    to_compact_graph,
    validate_edges,
)


def test_validate_edges(grid_edges):
    validate_edges(grid_edges, require_projected=True)
    with pytest.raises(TypeError):
        validate_edges(grid_edges.drop(columns="geometry").pipe(lambda d: d.__class__.__mro__[1](d)))
    with pytest.raises(ValueError):
        validate_edges(grid_edges.drop(columns="u"))
    with pytest.raises(ValueError):
        validate_edges(grid_edges.to_crs(4326), require_projected=True)


def test_nodes_from_edges(grid_edges):
    nodes = nodes_from_edges(grid_edges)
    assert len(nodes) == 16
    assert nodes.crs == grid_edges.crs
    assert (nodes.loc[1005, ["x", "y"]].tolist()) == [100.0, 100.0]
    assert nodes.loc[1005].geometry.equals(gpd.points_from_xy([100.0], [100.0])[0])


def test_nodes_from_empty_edges(grid_edges):
    nodes = nodes_from_edges(grid_edges.iloc[0:0])
    assert len(nodes) == 0 and nodes.index.name == "node_id"


def test_edge_weights(grid_edges):
    np.testing.assert_allclose(edge_weights(grid_edges), 100.0)
    np.testing.assert_allclose(edge_weights(grid_edges, None), 100.0)
    np.testing.assert_allclose(edge_weights(grid_edges, "max_speed"), 30.0)
    with_length = grid_edges.assign(length=7.0)
    np.testing.assert_allclose(edge_weights(with_length, "length"), 7.0)
    with pytest.raises(KeyError):
        edge_weights(grid_edges, "time")


def test_gdf_to_nx_multigraph(grid_edges):
    g = gdf_to_nx(grid_edges)
    assert isinstance(g, nx.MultiGraph) and not g.is_directed()
    assert g.number_of_nodes() == 16 and g.number_of_edges() == 24
    data = g.get_edge_data(1000, 1001)[0]
    assert data["length"] == 100.0 and data["highway"] == "residential"
    assert g.nodes[1005]["x"] == 100.0
    assert g.graph["crs"] == grid_edges.crs


def test_gdf_to_nx_directed_simple_keeps_shortest(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (0, 50), (10, 50), (10, 0)]), (1, 2, [(0, 0), (10, 0)])])
    g = gdf_to_nx(edges, directed=True, multigraph=False)
    assert isinstance(g, nx.DiGraph)
    assert g[1][2]["length"] == 10.0
    assert not g.has_edge(2, 1)


def test_gdf_to_nx_without_attributes_and_custom_nodes(grid_edges):
    nodes = nodes_from_edges(grid_edges).drop(columns=["x", "y"]).assign(pop=1)
    g = gdf_to_nx(grid_edges, nodes=nodes, attributes=False, length="len")
    data = g.get_edge_data(1000, 1001)[0]
    assert set(data) == {"len"}
    assert g.nodes[1000]["pop"] == 1 and g.nodes[1000]["x"] == 0.0


def test_round_trip(grid_edges):
    nodes, edges = nx_to_gdf(gdf_to_nx(grid_edges))
    assert len(nodes) == 16 and len(edges) == 24
    assert edges.crs == grid_edges.crs
    assert {"u", "v", "key", "geometry", "highway"} <= set(edges.columns)
    assert edges.length.sum() == pytest.approx(2400.0)
    # geometries start at u
    for u, geom in zip(edges.u, edges.geometry):
        assert geom.coords[0] == (nodes.loc[u, "x"], nodes.loc[u, "y"])


def test_nx_to_gdf_simple_graph_without_geometry():
    g = nx.Graph(crs="EPSG:2154")
    g.add_node("a", x=0.0, y=0.0)
    g.add_node("b", x=3.0, y=4.0)
    g.add_edge("b", "a", w=1)
    nodes, edges = nx_to_gdf(g)
    assert edges.length.iloc[0] == 5.0
    assert "key" not in edges.columns


def test_nx_to_gdf_reorients_undirected_geometry():
    g = nx.Graph()
    g.add_node(1, x=0.0, y=0.0)
    g.add_node(2, x=10.0, y=0.0)
    g.add_edge(2, 1, geometry=LineString([(0, 0), (5, 1), (10, 0)]))
    _, edges = nx_to_gdf(g)
    row = edges.iloc[0]
    assert row.geometry.coords[0] == ((0.0, 0.0) if row.u == 1 else (10.0, 0.0))


def test_nx_to_gdf_errors_and_empty():
    g = nx.Graph()
    g.add_node(1)
    with pytest.raises(ValueError):
        nx_to_gdf(g)
    nodes, edges = nx_to_gdf(nx.Graph())
    assert len(nodes) == 0 and len(edges) == 0


def test_to_compact_graph(grid_edges, directed_grid_edges):
    g = to_compact_graph(grid_edges)
    assert g.n == 16 and g.matrix.nnz == 48
    gd = to_compact_graph(directed_grid_edges.iloc[:24], directed=True)
    assert gd.matrix.nnz == 24
