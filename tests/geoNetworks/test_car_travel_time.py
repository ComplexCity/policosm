import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from policosm.geoNetworks.travel_time import (CAR_TRAFFIC_FACTORS, CONTROL_DELAYS_S, URBAN_CAR_LIMITS_KMH,
                                              car_travel_time)

# a straight 3-node street: 1 (0,0) -> 2 (360,0) -> 3 (720,0), plus a side street 2 -> 4 (360,360)


@pytest.fixture
def street(make_edges):
    return make_edges([
        (1, 2, [(0, 0), (360, 0)], {"highway": "primary", "max_speed": -1}),
        (2, 3, [(360, 0), (720, 0)], {"highway": "primary", "max_speed": 30}),
        (2, 4, [(360, 0), (360, 360)], {"highway": "residential", "max_speed": -1}),
    ])


def no_delays():
    return {key: 0.0 for key in CONTROL_DELAYS_S}


def test_running_speed_from_limits_tags_and_factors(street):
    out = car_travel_time(street, delays_s=no_delays())
    primary = URBAN_CAR_LIMITS_KMH["primary"] * CAR_TRAFFIC_FACTORS["primary"]
    np.testing.assert_allclose(out.speed_kmh, [primary, 30 * CAR_TRAFFIC_FACTORS["primary"],
                                               URBAN_CAR_LIMITS_KMH["residential"] * CAR_TRAFFIC_FACTORS["residential"]])
    np.testing.assert_allclose(out.time, 360 / (out.speed_kmh / 3.6))
    assert (out.delay == 0).all() and "time" not in street.columns
    ignored = car_travel_time(street, delays_s=no_delays(), use_max_speed=False)
    assert ignored.speed_kmh.iloc[1] == primary


def test_overrides_and_unknown_highway(street):
    edges = street.assign(highway=["primary", "mystery", "residential"])
    out = car_travel_time(edges, delays_s=no_delays(), use_max_speed=False,
                          limits_kmh={"primary": 72, "default": 36}, traffic_factors={"default": 1.0})
    assert out.speed_kmh.iloc[0] == pytest.approx(72 * CAR_TRAFFIC_FACTORS["primary"])
    assert out.speed_kmh.iloc[1] == pytest.approx(36.0)
    assert out.time.iloc[1] == pytest.approx(36.0)
    no_highway = car_travel_time(street.drop(columns="highway"), delays_s=no_delays(), use_max_speed=False)
    assert (no_highway.speed_kmh == URBAN_CAR_LIMITS_KMH["default"] * CAR_TRAFFIC_FACTORS["default"]).all()


def test_junction_and_control_delays(street):
    # node 2 is a junction (3 streets); node 3 has a stop sign
    out = car_travel_time(street, controls={3: "stop", 99: "stop"}, directed=True, column="t")
    assert out.delay.tolist() == [CONTROL_DELAYS_S["junction"], CONTROL_DELAYS_S["stop"], 0.0]
    np.testing.assert_allclose(out.t - out.delay, 360 / (out.speed_kmh / 3.6))
    undirected = car_travel_time(street, controls={3: "stop"}, directed=False)
    assert undirected.delay.tolist() == pytest.approx([1.0, 1.0 + CONTROL_DELAYS_S["stop"] / 2, 1.0])
    # unknown control values cost nothing
    assert car_travel_time(street, controls={3: "speed_camera"}, directed=True).delay.iloc[1] == 0.0


def test_controls_from_node_table(street):
    nodes = gpd.GeoDataFrame({"control": [None, "traffic_signals", None, None]}, index=[1, 2, 3, 4],
                             geometry=[Point(0, 0), Point(360, 0), Point(720, 0), Point(360, 360)], crs=2154)
    out = car_travel_time(street, nodes, directed=True)
    assert out.delay.iloc[0] == CONTROL_DELAYS_S["traffic_signals"]  # the signal replaces the junction delay


def test_signal_nodes_of_one_intersection_share_the_delay(make_edges):
    # an avenue crossing a signalised intersection mapped with one signal node per approach (10 m apart)
    edges = make_edges([(1, 2, [(0, 0), (90, 0)]), (2, 3, [(90, 0), (100, 0)]), (3, 4, [(100, 0), (110, 0)]),
                        (4, 5, [(110, 0), (200, 0)]), (6, 3, [(100, -90), (100, 0)])])
    controls = {2: "traffic_signals", 4: "traffic_signals", 6: "stop"}
    out = car_travel_time(edges, controls=controls, directed=True)
    signal = CONTROL_DELAYS_S["traffic_signals"]
    assert out.delay.iloc[0] == signal / 2 and out.delay.iloc[2] == signal / 2
    crossing = out.delay.iloc[:4].sum() - CONTROL_DELAYS_S["junction"]
    assert crossing == signal  # going through the intersection costs one wait
    three = car_travel_time(edges, controls={**controls, 3: "traffic_signals"}, directed=True)
    assert three.delay.iloc[:3].sum() == pytest.approx(1.5 * signal)  # passing 3 of the 3 approach nodes
    alone = car_travel_time(edges, controls={2: "traffic_signals"}, directed=True)
    assert alone.delay.iloc[0] == signal
    apart = car_travel_time(edges, controls=controls, directed=True, signal_radius=0)
    assert apart.delay.iloc[0] == signal


def test_path_interior_controls(street):
    edges = street.copy()
    edges["path"] = [[1, 7, 8, 2], [2, 3], None]
    out = car_travel_time(edges, controls={7: "traffic_signals", 8: "give_way"}, directed=True,
                          signal_radius=0)
    expected = CONTROL_DELAYS_S["junction"] + CONTROL_DELAYS_S["traffic_signals"] + CONTROL_DELAYS_S["give_way"]
    assert out.delay.iloc[0] == expected


def test_invalid_tables(street):
    with pytest.raises(ValueError):
        car_travel_time(street, limits_kmh={"primary": 0})
    with pytest.raises(ValueError):
        car_travel_time(street, traffic_factors={"primary": -1})
    with pytest.raises(ValueError):
        car_travel_time(street, delays_s={"stop": -1})
    with pytest.raises(ValueError):
        car_travel_time(street.to_crs(4326))
