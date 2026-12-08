import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point

from policosm.classes.multimodal import DEFAULT_WAITING_TIMES_S, MultimodalNetwork

# grid from tests/conftest.py: node 1000 + row*4 + col at (col*100, row*100)
# off-network stop 5000 at (300, 350): 50 m north of node 1015 (300, 300)


def transit(rows, crs="EPSG:2154"):
    """rows: (u, v, coords, route_id, mode, travel_time, extra-dict)"""
    records = []
    for u, v, coords, route_id, mode, travel_time, *extra in rows:
        record = {"u": u, "v": v, "route_id": route_id, "mode": mode, "travel_time": travel_time,
                  "geometry": LineString(coords)}
        if extra:
            record.update(extra[0])
        records.append(record)
    return gpd.GeoDataFrame(records, geometry="geometry", crs=crs)


@pytest.fixture
def subway():
    # 1000 (0,0) -> 5000 (300,350), 60 s ride, headway 240 s -> wait 120 s
    return transit([(1000, 5000, [(0, 0), (300, 350)], 7, "subway", 60.0, {"headway": 240.0})])


@pytest.fixture
def network(grid_edges, subway):
    return MultimodalNetwork(walk_speed=1.0).build(grid_edges, subway)


def test_edge_kinds_and_counts(network):
    counts = network.edges["kind"].value_counts().to_dict()
    assert counts == {"walk": 48, "connector": 2, "ride": 1, "board": 2, "alight": 2}
    assert network.edges.crs.to_epsg() == 2154
    layers = network.edges.groupby("kind")["layer"].unique().map(list).to_dict()
    assert layers == {"walk": ["road"], "ride": ["transit"], "connector": ["virtual"],
                      "board": ["virtual"], "alight": ["virtual"]}
    connector = network.edges[network.edges.kind == "connector"]
    assert set(zip(connector.u, connector.v)) == {(5000, 1015), (1015, 5000)}
    np.testing.assert_allclose(connector.time, 50.0)
    walk = network.edges[network.edges.kind == "walk"]
    np.testing.assert_allclose(walk.time, 100.0)
    assert walk.route_id.isna().all()
    ride = network.edges[network.edges.kind == "ride"].iloc[0]
    assert ride.time == 60.0 and ride.route_id == 7 and ride["mode"] == "subway"
    board = network.edges[network.edges.kind == "board"]
    np.testing.assert_allclose(board.time, 120.0)  # headway / 2
    assert (network.edges[network.edges.kind == "alight"].time == 0).all()


def test_route_stop_nodes(network):
    rs = network.route_stops
    assert len(rs) == 2
    assert rs.index.min() > 5000  # fresh ids above every input id
    assert rs.stop_id.tolist() == [1000, 5000] and rs.sequence.tolist() == [0, 1]
    assert (rs.route_id == 7).all()


def test_travel_times_hand_computed(network):
    times = network.travel_times([1000])
    assert times.name == "time" and times.index.name == "node_id"
    assert times[1000] == 0.0
    assert times[5000] == 180.0                     # wait 120 + ride 60
    assert times[1015] == 230.0                     # + connector 50 (walking: 600)
    assert times[1014] == 330.0                     # + one block (walking: 500)
    assert times[1003] == 300.0                     # walking is faster
    assert times.is_monotonic_increasing
    assert not times.index.isin(network.route_stops.index).any()
    with_virtual = network.travel_times([1000], include_route_stops=True)
    assert len(with_virtual) == len(times) + 2


def test_walk_edges_keep_their_layer(grid_edges, subway):
    walk = grid_edges.assign(layer=["virtual"] + [None] * (len(grid_edges) - 1))
    edges = MultimodalNetwork().build(walk, subway).edges
    walk_rows = edges[edges.kind == "walk"]
    assert (walk_rows.layer == "virtual").sum() == 2  # both directions of the first edge
    assert (walk_rows.layer == "road").sum() == 46
    assert (edges[edges.kind == "ride"].layer == "transit").all()


def test_travel_times_layer_rules(network):
    walk_only = network.travel_times([1000], rules={"transit": None})
    assert walk_only[1015] == 600.0 and walk_only[1014] == 500.0
    assert 5000 in walk_only.index  # still reachable through its connector
    penalised = network.travel_times([1000], rules={"virtual": lambda r: r.time + 100})
    # board (120+100) + ride 60 + alight (0+100) + connector (50+100) = 530 < 600 walking
    assert penalised[1015] == 530.0
    assert network.travel_times([1000])[1015] == 230.0  # default graph is not affected by rules
    with pytest.raises(ValueError):
        network.travel_times([1000], rules={"road": -1})


def test_travel_times_cutoff_and_single_origin(network):
    times = network.travel_times(1000, cutoff=200.0)
    assert times.max() <= 200.0
    assert 1015 not in times.index and 5000 in times.index


def test_travel_times_from_points(network):
    times = network.travel_times([Point(-10, 0)])  # 10 m west of node 1000
    assert times[1000] == 10.0 and times[1015] == 240.0
    series = gpd.GeoSeries([Point(-10, 0)], crs=2154).to_crs(4326)
    assert network.travel_times(series)[1015] == pytest.approx(240.0, abs=1e-3)
    assert network.travel_times([Point(-1000, 0)]).empty  # farther than max_connection_distance


def test_travel_times_errors(grid_edges, subway, network):
    with pytest.raises(KeyError):
        network.travel_times([123456])
    with pytest.raises(RuntimeError):
        MultimodalNetwork().travel_times([1000])
    assert network.travel_times([]).empty


def test_transfer_between_lines_costs_a_new_wait(grid_edges, subway):
    # tram from 5000 back to 1003 (300, 0), 30 s, no headway -> default tram wait 300 s
    tram = transit([(5000, 1003, [(300, 350), (300, 0)], 8, "tram", 30.0)])
    network = MultimodalNetwork(walk_speed=1.0).build(grid_edges, pd.concat([subway, tram]))
    board = network.edges[(network.edges.kind == "board") & (network.edges.route_id == 8)]
    np.testing.assert_allclose(board.time, DEFAULT_WAITING_TIMES_S["tram"])
    times = network.travel_times([5000])
    assert times[1003] == 330.0  # wait 300 + ride 30 (walking: 50 + 300 = 350)


def test_contiguous_segments_share_route_stop_nodes(grid_edges):
    line = transit([
        (1000, 1003, [(0, 0), (300, 0)], 1, "bus", 10.0, {"sequence": 0}),
        (1003, 1015, [(300, 0), (300, 300)], 1, "bus", 10.0, {"sequence": 1}),
        (1012, 1000, [(0, 300), (0, 0)], 2, "bus", 10.0, {"sequence": 0}),
    ])
    network = MultimodalNetwork(walk_speed=1.0, waiting_times={"bus": 5.0}).build(grid_edges, line)
    assert len(network.route_stops) == 5  # 3 for route 1, 2 for route 2
    times = network.travel_times([1000])
    assert times[1015] == 25.0  # one wait, two rides, no second wait at 1003


def test_non_contiguous_segments_start_new_chain(grid_edges):
    line = transit([
        (1000, 1003, [(0, 0), (300, 0)], 1, "bus", 10.0),
        (1012, 1015, [(0, 300), (300, 300)], 1, "bus", 10.0),
    ])
    network = MultimodalNetwork(walk_speed=1.0).build(grid_edges, line)
    assert len(network.route_stops) == 4


def test_entry_and_exit_only_roles(grid_edges):
    line = transit([(1000, 1003, [(0, 0), (300, 0)], 1, "bus", 10.0,
                     {"u_role": "stop_exit_only", "v_role": "stop_entry_only"})])
    network = MultimodalNetwork(walk_speed=1.0).build(grid_edges, line)
    board = network.edges[network.edges.kind == "board"]
    alight = network.edges[network.edges.kind == "alight"]
    assert board.u.tolist() == [1003]   # cannot board at the exit-only stop
    assert alight.v.tolist() == [1000]  # cannot alight at the entry-only stop
    assert network.travel_times([1000])[1003] == 300.0  # walking only


def test_foot_filter(grid_edges, subway):
    edges = grid_edges.copy()
    edges["foot"] = pd.Series(True, index=edges.index, dtype=object)
    edges.loc[(edges.u == 1000) & (edges.v == 1001), "foot"] = False
    edges.loc[(edges.u == 1001) & (edges.v == 1002), "foot"] = None
    network = MultimodalNetwork().build(edges, subway)
    walk = network.edges[network.edges.kind == "walk"]
    assert len(walk) == 44
    assert not ((walk.u == 1000) & (walk.v == 1001)).any() and not ((walk.u == 1001) & (walk.v == 1000)).any()
    no_column = MultimodalNetwork(foot_column="pedestrian").build(edges, subway)
    assert (no_column.edges.kind == "walk").sum() == 48


def test_stop_branched_like_a_building(grid_edges):
    # stop 6000 at (150, -20): 20 m south of the middle of edge 1001 (100, 0) - 1002 (200, 0)
    line = transit([(1000, 6000, [(0, 0), (150, -20)], 3, "bus", 10.0)])
    network = MultimodalNetwork(walk_speed=1.0).build(grid_edges, line)
    links = network.stop_links
    assert list(links.index) == [6000] and links.index.name == "stop_id"
    assert links.loc[6000, "node_id"] == 6000 and links.loc[6000, "distance"] == pytest.approx(20.0)
    projection = links.loc[6000, "projection_node"]
    assert projection < 0  # new node splitting the street
    walk = network.edges[network.edges.kind == "walk"]
    split = walk[(walk.u == projection) | (walk.v == projection)]
    assert sorted(split.length.round(6)) == [50.0] * 4  # 1001-x and x-1002, both directions
    assert not ((walk.u == 1001) & (walk.v == 1002)).any()
    connector = network.edges[network.edges.kind == "connector"]
    assert set(zip(connector.u, connector.v)) == {(6000, projection), (projection, 6000)}
    assert (connector.layer == "virtual").all()
    np.testing.assert_allclose(connector.time, 20.0)
    times = network.travel_times([1001])
    assert times[projection] == 50.0 and times[6000] == 70.0  # walk to the stop along the street


def test_walk_components_are_joined(grid_edges, make_edges, subway):
    island = make_edges([(1, 2, [(500, 0), (600, 0)])])  # 200 m east of node 1003 (300, 0)
    walk = pd.concat([grid_edges, island], ignore_index=True)
    joined = MultimodalNetwork(walk_speed=1.0).build(walk, subway)
    times = joined.travel_times([1000], include_route_stops=True)
    assert times[2] == 300.0 + 200.0 + 100.0
    virtual_walk = joined.edges[(joined.edges.kind == "walk") & (joined.edges.layer == "virtual")]
    assert len(virtual_walk) == 2  # the component connector, both directions
    apart = MultimodalNetwork(walk_speed=1.0, connect_walk_components=False).build(walk, subway)
    assert 2 not in apart.travel_times([1000]).index


def test_building_on_forbidden_street_stays_reachable(make_edges, subway, grid_edges):
    # a motorway pedestrians cannot use, with a building branched to it
    motorway = make_edges([(7, 8, [(0, -100), (300, -100)], {"foot": False}),
                           (9, 7, [(0, -120), (0, -100)], {"foot": True})])
    walk = pd.concat([grid_edges.assign(foot=True), motorway], ignore_index=True)
    network = MultimodalNetwork(walk_speed=1.0).build(walk, subway)
    times = network.travel_times([1000])
    assert 9 in times.index and 7 in times.index  # joined to the grid by a connector
    assert times[7] == 100.0 and times[9] == 120.0


def test_link_every_stop_when_no_max_distance(grid_edges):
    far = transit([(1000, 7000, [(0, 0), (0, 2000)], 4, "train", 60.0)])
    assert MultimodalNetwork(max_connection_distance=300).build(grid_edges, far).unconnected_stops == [7000]
    network = MultimodalNetwork(walk_speed=1.0, max_connection_distance=None).build(grid_edges, far)
    assert network.unconnected_stops == []
    assert network.travel_times([Point(0, 5000)])[1012] == pytest.approx(4700.0)  # no origin limit either
    with pytest.raises(ValueError):
        MultimodalNetwork(max_connection_distance=-1)


def test_unconnected_stop(grid_edges, subway):
    network = MultimodalNetwork(walk_speed=1.0, max_connection_distance=10.0).build(grid_edges, subway)
    assert network.unconnected_stops == [5000]
    assert (network.edges.kind == "connector").sum() == 0
    assert 1015 not in network.travel_times([1000], cutoff=250).index


def test_empty_walk_network(grid_edges, subway):
    network = MultimodalNetwork().build(grid_edges.iloc[0:0], subway)
    assert network.unconnected_stops == [1000, 5000]
    assert network.travel_times([Point(0, 0)]).empty
    assert network.travel_times([1000])[5000] == 120.0 + 60.0


def test_transit_in_other_crs_is_reprojected(grid_edges, subway):
    network = MultimodalNetwork(walk_speed=1.0).build(grid_edges, subway.to_crs(4326))
    ride = network.edges[network.edges.kind == "ride"]
    assert ride.length.iloc[0] == pytest.approx(np.hypot(300, 350), rel=1e-6)


def test_build_errors(grid_edges, subway):
    with pytest.raises(ValueError):
        MultimodalNetwork().build(grid_edges.to_crs(4326), subway)
    with pytest.raises(ValueError):
        MultimodalNetwork().build(grid_edges.set_crs(None, allow_override=True), subway)
    with pytest.raises(ValueError):
        MultimodalNetwork().build(grid_edges, subway.drop(columns="travel_time"))
    with pytest.raises(TypeError):
        MultimodalNetwork().build(grid_edges, subway.assign(u="a"))
    with pytest.raises(ValueError):
        MultimodalNetwork(walk_speed=0)
    with pytest.raises(ValueError):
        MultimodalNetwork(max_connection_distance=-1)


def test_waiting_time():
    network = MultimodalNetwork(waiting_times={"bus": 100.0})
    assert network.waiting_time("bus") == 100.0
    assert network.waiting_time("bus", 600.0) == 300.0
    assert network.waiting_time("bus", np.nan) == 100.0
    assert network.waiting_time("bus", 0.0) == 100.0
    assert network.waiting_time("zeppelin") == DEFAULT_WAITING_TIMES_S["default"]


def test_end_to_end_with_transportation(tmp_path, make_edges):
    from policosm.classes.transportation import Transportation

    osm = """<?xml version='1.0' encoding='UTF-8'?>
<osm version='0.6'>
  <node id='1' lat='48.85' lon='2.350'/><node id='2' lat='48.85' lon='2.360'/>
  <node id='3' lat='48.85' lon='2.370'/>
  <way id='10'><nd ref='1'/><nd ref='2'/><nd ref='3'/></way>
  <relation id='20'>
    <member type='node' ref='1' role='stop'/><member type='node' ref='3' role='stop'/>
    <member type='way' ref='10' role=''/>
    <tag k='type' v='route'/><tag k='route' v='tram'/><tag k='interval' v='10'/>
  </relation>
</osm>"""
    path = tmp_path / "line.osm"
    path.write_text(osm)
    transport = Transportation().apply_file(path).process(epsg=2154)
    stops = transport.physical_stops()
    a, b = stops.loc[1].geometry, stops.loc[3].geometry
    walk = make_edges([(1, 3, [(a.x, a.y), (b.x, b.y)])])
    network = MultimodalNetwork().build(walk, transport.transit_edges)
    ride_time = transport.transit_edges.travel_time.iloc[0]
    walk_time = a.distance(b) / 1.33
    assert network.travel_times([1])[3] == pytest.approx(min(walk_time, 300.0 + ride_time))
