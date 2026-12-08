import numpy as np
import pandas as pd
import pytest

from policosm.geoNetworks.clean import component_labels
from policosm.geoNetworks.components import CONNECTOR_DEFAULTS, connect_components, connector_attributes
from policosm.geoNetworks.travel_time import (
    DEFAULT_SPEEDS_M_S,
    add_travel_time,
    reachable_nodes,
)


# ------------------------------------------------------------------ components

@pytest.fixture
def islands(make_grid, make_edges):
    grid = make_grid(3, 100.0)  # nodes 1000..1008, x,y in [0, 200]
    extra = make_edges([
        (1, 2, [(250, 0), (260, 0)]),     # 50 m east of node 1002 (200, 0)
        (3, 4, [(200, 400), (200, 410)]),  # 200 m north of node 1008 (200, 200)
    ])
    edges = pd.concat([grid, extra], ignore_index=True)
    edges.index.name = "edge_id"
    return edges


def test_connector_attributes(grid_edges):
    attrs = connector_attributes(grid_edges.columns, {"highway": "footway", "extra": 1})
    assert attrs["highway"] == "footway" and attrs["extra"] == 1 and attrs["motorcar"] is False
    assert connector_attributes(["u", "v"]) == {}
    assert set(CONNECTOR_DEFAULTS) <= set(grid_edges.columns)


def test_connect_components(islands):
    out = connect_components(islands)
    assert len(out) == len(islands) + 2
    assert component_labels(out).max() == 0
    connectors = out.iloc[len(islands):]
    assert set(connectors.osm_id) == {"connector-0", "connector-1"}
    assert sorted(connectors.length.round(6)) == [50.0, 200.0]
    assert (connectors.highway == "path").all() and (~connectors.motorcar.astype(bool)).all()
    assert (connectors.layer == "virtual").all() and (out.layer.iloc[:len(islands)] == "road").all()
    assert list(out.index[-2:]) == [len(islands), len(islands) + 1]
    assert len(islands) == 14  # input not modified


def test_connect_components_max_distance_directed_and_attributes(islands):
    out = connect_components(islands, max_distance=100, directed=True, highway="footway", level=1,
                             attributes={"foot_safety": 3})
    connectors = out.iloc[len(islands):]
    assert len(connectors) == 2
    assert set(connectors.osm_id) == {"connector-0", "connector-0-r"}
    assert (connectors.highway == "footway").all() and (connectors.level == 1).all()
    assert (connectors.foot_safety == 3).all()
    assert set(zip(connectors.u, connectors.v)) == {(1, 1002), (1002, 1)}


def test_connect_components_noop(grid_edges):
    assert len(connect_components(grid_edges)) == 24
    assert len(connect_components(grid_edges.iloc[0:0])) == 0


def test_connect_components_string_index(islands):
    edges = islands.copy()
    edges.index = [f"e{i}" for i in range(len(edges))]
    out = connect_components(edges)
    assert list(out.index[-2:]) == ["added-0", "added-1"]


# ------------------------------------------------------------------ travel time

def test_add_travel_time_modes(grid_edges):
    walk = add_travel_time(grid_edges)
    np.testing.assert_allclose(walk.time, 100 / 1.33)
    bike = add_travel_time(grid_edges, mode="bicycle", column="t")
    np.testing.assert_allclose(bike.t, 100 / DEFAULT_SPEEDS_M_S["bicycle"])
    assert "time" not in grid_edges.columns


def test_add_travel_time_car_by_level(grid_edges):
    edges = grid_edges.copy()
    edges.loc[edges.index[0], "level"] = 6
    edges.loc[edges.index[1], "level"] = 42  # unknown level -> default car speed
    car = add_travel_time(edges, mode="motorcar")
    assert car.time.iloc[0] == pytest.approx(100 / (70 / 3.6))
    assert car.time.iloc[1] == pytest.approx(100 / DEFAULT_SPEEDS_M_S["motorcar"])
    assert car.time.iloc[2] == pytest.approx(100 / (30 / 3.6))
    nolevel = add_travel_time(edges.drop(columns="level"), mode="motorcar")
    np.testing.assert_allclose(nolevel.time, 100 / DEFAULT_SPEEDS_M_S["motorcar"])


def test_add_travel_time_custom_speeds_and_max_speed(grid_edges):
    edges = grid_edges.copy()
    edges["max_speed"] = [50] + ["walk"] + [-1] * 22
    custom = add_travel_time(edges, mode="bicycle", speeds_by_level={3: 18.0})
    np.testing.assert_allclose(custom.time, 20.0)
    car = add_travel_time(edges, mode="motorcar", use_max_speed=True)
    assert car.time.iloc[0] == pytest.approx(100 / (50 / 3.6))
    assert car.time.iloc[1] == pytest.approx(100 / (30 / 3.6))  # unparsable max_speed ignored
    slow = edges.assign(max_speed=3)
    foot = add_travel_time(slow, use_max_speed=True)
    np.testing.assert_allclose(foot.time, 100 / (3 / 3.6))
    fixed = add_travel_time(edges, mode="motorcar", speed_m_s=10)
    np.testing.assert_allclose(fixed.time, 10.0)


def test_add_travel_time_errors(grid_edges):
    with pytest.raises(ValueError):
        add_travel_time(grid_edges, mode="plane")
    with pytest.raises(ValueError):
        add_travel_time(grid_edges, speed_m_s=0)
    with pytest.raises(ValueError):
        add_travel_time(grid_edges, speeds_by_level={3: 0})
    with pytest.raises(ValueError):
        add_travel_time(grid_edges.to_crs(4326))


def test_reachable_nodes(grid_edges):
    edges = add_travel_time(grid_edges, speed_m_s=1.0)
    reached = reachable_nodes(edges, [1000], cutoff=200)
    # 1000 (0), 1001/1004 (100), 1002/1005/1008 (200)
    assert reached.to_dict() == {1000: 0.0, 1001: 100.0, 1004: 100.0, 1002: 200.0, 1005: 200.0, 1008: 200.0}
    assert reached.name == "time" and reached.index.name == "node_id"
    full = reachable_nodes(edges, [1000, 1015], weight=None)
    assert full.max() == 300.0 and len(full) == 16
    offset = reachable_nodes(edges, [1000, 1015], offsets=[50, 0], cutoff=150)
    assert offset[1000] == 50.0 and offset[1015] == 0.0 and offset[1011] == 100.0


def test_reachable_nodes_directed_and_errors(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (10, 0)]), (2, 3, [(10, 0), (20, 0)])])
    assert list(reachable_nodes(edges, [3], weight=None, directed=True).index) == [3]
    assert len(reachable_nodes(edges, [3], weight=None)) == 3
    assert len(reachable_nodes(edges, [], weight=None)) == 0
    with pytest.raises(KeyError):
        reachable_nodes(edges, [99], weight=None)
