"""gdf_to_gt (with a stand-in graph_tool module), basic_edges, connect_points and the optional grade histogram."""
import sys
import types

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import Point, Polygon

from policosm.geoNetworks import basic_edges, connect_points, gdf_to_gt
from policosm.geoNetworks.convert import BASIC_COLUMNS
from policosm.geoNetworks.travel_time import add_travel_time, reachable_nodes


class _Prop:
    def __init__(self, value_type, size):
        self.type = value_type
        self.a = np.zeros(size) if value_type != "string" else None
        self.values = {}

    def __setitem__(self, key, value):
        self.values[key] = value

    def __getitem__(self, key):
        return self.values[key] if self.type == "string" else self.a[key]


class _Graph:
    """The subset of graph_tool.Graph used by gdf_to_gt; vertices and edges are plain integers."""

    def __init__(self, directed=True):
        self.directed, self.n, self.edge_list = directed, 0, []
        self.vp, self.ep, self.gp = {}, {}, {}
        self.edge_index = {}

    def add_vertex(self, n):
        self.n += n

    def add_edge_list(self, pairs):
        self.edge_list = [tuple(p) for p in pairs]
        self.edge_index = {i: i for i in range(len(self.edge_list))}

    def num_vertices(self):
        return self.n

    def vertex(self, i):
        return i

    def edges(self):
        return iter(range(len(self.edge_list))[::-1])  # any order: properties must use edge_index

    def new_graph_property(self, value_type, value):
        return value

    def new_vertex_property(self, value_type):
        return _Prop(value_type, self.n)

    def new_edge_property(self, value_type):
        return _Prop(value_type, len(self.edge_list))


@pytest.fixture
def fake_graph_tool(monkeypatch):
    module = types.ModuleType("graph_tool")
    module.Graph = _Graph
    monkeypatch.setitem(sys.modules, "graph_tool", module)
    return module


def test_gdf_to_gt(grid_edges, fake_graph_tool):
    edges = grid_edges.assign(name=[f"street {i}" for i in range(len(grid_edges))])
    g = gdf_to_gt(edges)
    assert not g.directed and g.n == 16 and len(g.edge_list) == len(edges)
    ids = g.vp["node_id"].a
    first = g.edge_list[0]
    assert (ids[first[0]], ids[first[1]]) == (edges["u"].iloc[0], edges["v"].iloc[0])
    np.testing.assert_allclose(g.ep["length"].a, edges.length)
    assert g.ep["name"][3] == "street 3" and g.ep["foot"].type == "bool"
    assert g.gp["crs"].endswith("2154")
    assert set(g.ep) == {"edge_id", "length", *[c for c in edges.columns if c not in ("u", "v", "geometry")]}
    light = gdf_to_gt(edges, directed=True, attributes=["level", "missing"])
    assert light.directed and set(light.ep) == {"edge_id", "length", "level"}
    assert set(gdf_to_gt(edges.assign(length=1.0), attributes=False).ep) == {"edge_id"}


def test_gdf_to_gt_without_graph_tool(grid_edges, monkeypatch):
    monkeypatch.setitem(sys.modules, "graph_tool", None)
    with pytest.raises(ImportError, match="gdf_to_nx"):
        gdf_to_gt(grid_edges)
    monkeypatch.setitem(sys.modules, "graph_tool", types.ModuleType("graph_tool"))  # stub without extension
    with pytest.raises(ImportError):
        gdf_to_gt(grid_edges)


def test_basic_edges(grid_edges):
    heavy = grid_edges.assign(energy=1.0, ele_u=2.0, name="x")
    light = basic_edges(heavy)
    assert set(light.columns) == ({c for c in BASIC_COLUMNS if c in heavy.columns} | {"geometry"})
    assert "name" in basic_edges(heavy, keep="name").columns
    assert {"name", "energy"} <= set(basic_edges(heavy, keep=["name", "energy"]).columns)
    assert "energy" in heavy.columns  # input unchanged


def test_connect_points_any_input(grid_edges):
    lonlat = gpd.GeoSeries([Point(100, -10)], crs=2154).to_crs(4326).iloc[0]
    network, ids = connect_points(grid_edges, [(lonlat.x, lonlat.y)], crs=4326)
    assert ids.notna().all() and ids.iloc[0] in set(network["u"]) | set(network["v"])
    timed = add_travel_time(network)
    assert ids.iloc[0] in reachable_nodes(timed, ids.tolist()).index
    # a single tuple, shapely points and a polygon in the network CRS
    _, one = connect_points(grid_edges, (50, -5))
    _, single = connect_points(grid_edges, Point(50, -5))
    assert len(one) == len(single) == 1
    square = Polygon([(140, 140), (160, 140), (160, 160), (140, 160)])
    _, mixed = connect_points(grid_edges, [Point(50, -5), square])
    assert mixed.notna().all()
    # GeoSeries in another CRS is reprojected; a GeoSeries without CRS takes the crs argument
    series = gpd.GeoSeries([Point(50, -5)], crs=2154).to_crs(3857)
    _, projected = connect_points(grid_edges, series)
    assert projected.notna().all()
    raw = gpd.GeoSeries([Point(lonlat.x, lonlat.y)])
    _, naive = connect_points(grid_edges, gpd.GeoDataFrame(geometry=raw), crs=4326)
    assert naive.notna().all()
    _, far = connect_points(grid_edges, [(1000, 1000)], max_distance=50)
    assert far.isna().all()


def test_histogram_is_optional(make_edges):
    from policosm.geoFunctions.elevation import FunctionProvider
    from policosm.geoNetworks.grades import HIST_COLUMNS, TERRAIN_COLUMNS, add_grades

    edges = make_edges([(1, 2, [(0, 0), (100, 0)])])
    slope = FunctionProvider(lambda x, y: 0.05 * x, crs=2154)
    basic = add_grades(edges, provider=slope, smooth=0)
    assert set(TERRAIN_COLUMNS) <= set(basic.columns) and not set(HIST_COLUMNS) & set(basic.columns)
    assert set(HIST_COLUMNS) <= set(add_grades(edges, provider=slope, smooth=0, histogram=True).columns)
