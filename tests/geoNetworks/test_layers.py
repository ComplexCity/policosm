import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString

from policosm.geoNetworks import layers
from policosm.geoNetworks.layers import (LAYER_COLUMN, LAYERS, ROAD, TRANSIT, VIRTUAL, combine_layers, ensure_layer,
                                         layer_mask, layer_summary, layer_weights, node_layers, select_layers,
                                         set_layer, transfer_nodes)
from policosm.geoNetworks.travel_time import reachable_nodes


# road: 1 -(100 m)- 2 -(100 m)- 3 ; transit: 1 -> 3 (one ride) ; virtual: 10 -> 1 (building branch)
@pytest.fixture
def road(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (200, 0)])])
    edges["time"] = [100.0, 100.0]
    return edges


@pytest.fixture
def transit():
    return gpd.GeoDataFrame({"u": [1], "v": [3], "travel_time": [30.0], "route_id": [7],
                             "geometry": [LineString([(0, 0), (200, 0)])]}, geometry="geometry", crs="EPSG:2154")


@pytest.fixture
def branch():
    return gpd.GeoDataFrame({"u": [10], "v": [1], "geometry": [LineString([(0, -20), (0, 0)])]},
                            geometry="geometry", crs="EPSG:2154")


@pytest.fixture
def net(road, transit, branch):
    return combine_layers(road, transit, branch, layers=[ROAD, TRANSIT, VIRTUAL])


def test_constants():
    assert LAYER_COLUMN == "layer" and LAYERS == ("road", "transit", "virtual")


def test_set_and_ensure_layer(road):
    out = set_layer(road, "bus")
    assert (out.layer == "bus").all() and "layer" not in road.columns
    with pytest.raises(ValueError):
        set_layer(road, "")
    with pytest.raises(ValueError):
        set_layer(road, None)
    assert (ensure_layer(road).layer == ROAD).all()
    partial = road.assign(layer=[TRANSIT, None])
    assert ensure_layer(partial, default=VIRTUAL).layer.tolist() == [TRANSIT, VIRTUAL]
    assert (ensure_layer(road, column="net").net == ROAD).all()
    with pytest.raises(ValueError):
        set_layer(road.drop(columns="u"), ROAD)


def test_combine_layers(net, road):
    assert len(net) == 4 and net.index.name == "edge_id" and list(net.index) == [0, 1, 2, 3]
    assert net.layer.tolist() == [ROAD, ROAD, TRANSIT, VIRTUAL]
    assert net.source_table.tolist() == [0, 0, 1, 2]
    assert net.source_index.tolist() == list(road.index) + [0, 0]
    assert net.crs.to_epsg() == 2154
    assert np.isnan(net.loc[2, "time"]) and net.loc[2, "travel_time"] == 30.0  # union of columns


def test_combine_layers_existing_column_and_reprojection(road, transit):
    tagged = pd.concat([set_layer(road.iloc[:1], ROAD), set_layer(road.iloc[1:], "cycle")])
    out = combine_layers(tagged, set_layer(transit.to_crs(4326), TRANSIT))
    assert out.layer.tolist() == [ROAD, "cycle", TRANSIT]
    assert out.crs.to_epsg() == 2154
    assert out.geometry.iloc[2].length == pytest.approx(200.0, abs=1e-3)


def test_combine_layers_errors(road, transit):
    with pytest.raises(ValueError):
        combine_layers()
    with pytest.raises(ValueError):
        combine_layers(road, transit, layers=[ROAD])
    with pytest.raises(ValueError, match="without a layer"):
        combine_layers(road, transit)
    with pytest.raises(ValueError, match="without a layer"):
        combine_layers(road.assign(layer=[ROAD, None]))


def test_layer_mask_and_select(net):
    assert layer_mask(net).all()
    assert layer_mask(net, include=ROAD).tolist() == [True, True, False, False]
    assert layer_mask(net, exclude=[VIRTUAL, TRANSIT]).tolist() == [True, True, False, False]
    assert layer_mask(net, include=[ROAD, TRANSIT], exclude=ROAD).tolist() == [False, False, True, False]
    assert list(select_layers(net, exclude=VIRTUAL).index) == [0, 1, 2]
    assert select_layers(net, include="nope").empty
    with pytest.raises(KeyError):
        layer_mask(net.drop(columns="layer"))


def test_node_layers_and_transfer_nodes(net):
    per_node = node_layers(net)
    assert per_node.index.name == "node_id" and per_node.name == "layer"
    assert per_node.to_dict() == {1: (ROAD, TRANSIT, VIRTUAL), 2: (ROAD,), 3: (ROAD, TRANSIT), 10: (VIRTUAL,)}
    assert sorted(transfer_nodes(net)) == [1, 3]
    assert sorted(transfer_nodes(net, between=(ROAD, TRANSIT))) == [1, 3]
    assert list(transfer_nodes(net, between=[ROAD, VIRTUAL])) == [1]
    assert list(transfer_nodes(net, between=[TRANSIT, VIRTUAL, ROAD])) == [1]
    with pytest.raises(ValueError):
        transfer_nodes(net, between=ROAD)
    with pytest.raises(KeyError):
        node_layers(net.drop(columns="layer"))


def test_layer_weights_rules(net):
    out = layer_weights(net, {ROAD: "time", TRANSIT: "travel_time", VIRTUAL: 0})
    assert out.cost.tolist() == [100.0, 100.0, 30.0, 0.0]
    assert "cost" not in net.columns  # input untouched
    # default applies to unlisted layers, None forbids them
    out = layer_weights(net, {TRANSIT: None}, default="length", column="w")
    assert list(out.index) == [0, 1, 3]
    np.testing.assert_allclose(out.w, [100.0, 100.0, 20.0])  # geometry length fallback
    assert list(layer_weights(net, {ROAD: "time"}).index) == [0, 1]  # default None drops others
    # callable rule
    out = layer_weights(net, {ROAD: lambda r: r.time * 2, TRANSIT: lambda r: r.travel_time + 60, VIRTUAL: 5.0})
    assert out.cost.tolist() == [200.0, 200.0, 90.0, 5.0]
    # integers and numpy numbers are numbers, not column names
    assert layer_weights(net, {}, default=np.int64(3)).cost.tolist() == [3.0] * 4


def test_layer_weights_errors(net):
    with pytest.raises(KeyError):
        layer_weights(net.drop(columns="layer"), {})
    with pytest.raises(KeyError, match="speed"):
        layer_weights(net, {ROAD: "speed"})
    with pytest.raises(ValueError, match="negative"):
        layer_weights(net, {ROAD: -1})
    with pytest.raises(ValueError, match="negative or missing"):
        layer_weights(net, {TRANSIT: "time"})  # NaN on transit rows
    with pytest.raises(ValueError, match="one value per edge"):
        layer_weights(net, {ROAD: lambda r: [1.0]})
    with pytest.raises(TypeError):
        layer_weights(net, {ROAD: True})
    with pytest.raises(TypeError):
        layer_weights(net, {ROAD: [1, 2]})


def test_layer_weights_drive_shortest_paths(net):
    # from the building (10): walk 1 -> 3 costs 200 s, the ride 30 s + boarding penalty
    costs = layer_weights(net, {ROAD: "time", TRANSIT: lambda r: r.travel_time + 120, VIRTUAL: 10})
    times = reachable_nodes(costs, sources=[10], weight="cost", directed=True)
    assert times[1] == 10.0 and times[3] == 160.0
    walk = layer_weights(net, {ROAD: "time", VIRTUAL: 10})
    times = reachable_nodes(walk, sources=[10], weight="cost", directed=False)
    assert times[3] == 210.0
    roads_only = reachable_nodes(layer_weights(net, {ROAD: "time"}), sources=[1], weight="cost")
    assert 10 not in roads_only.index


def test_layer_summary(net):
    summary = layer_summary(net)
    assert list(summary.index) == [ROAD, TRANSIT, VIRTUAL]
    assert summary.edges.tolist() == [2, 1, 1] and summary.nodes.tolist() == [3, 2, 2]
    np.testing.assert_allclose(summary.length, [200.0, 200.0, 20.0])
    assert summary.transfer_nodes.tolist() == [2, 2, 1]
    with pytest.raises(KeyError):
        layer_summary(net.drop(columns="layer"))


def test_exported_from_geonetworks():
    import policosm.geoNetworks as gn

    assert gn.layers is layers and "layers" in gn.__all__
