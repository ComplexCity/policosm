import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, MultiLineString, Point

from policosm.classes.transportation import (
    DEFAULT_SPEEDS_KMH,
    Transportation,
    chain_ways,
    parse_interval,
    transit_edges_from_routes,
)

LAT = 48.85
LON0 = 2.35
STEP = 0.001


def lon(k):
    return LON0 + STEP * k


TRANSIT_OSM = f"""<?xml version='1.0' encoding='UTF-8'?>
<osm version='0.6'>
  <node id='1' lat='{LAT}' lon='{lon(0)}'><tag k='name' v='Gare'/><tag k='public_transport' v='stop_position'/></node>
  <node id='2' lat='{LAT}' lon='{lon(1)}'/>
  <node id='3' lat='{LAT}' lon='{lon(2)}'/>
  <node id='4' lat='{LAT}' lon='{lon(3)}'><tag k='name' v='Mairie'/></node>
  <node id='5' lat='{LAT}' lon='{lon(4)}'/>
  <node id='6' lat='{LAT}' lon='{lon(5)}'><tag k='name' v='Port'/></node>
  <node id='11' lat='{LAT + 0.0001}' lon='{lon(1)}'/>
  <node id='12' lat='{LAT + 0.0001}' lon='{lon(1) + 0.0002}'/>
  <node id='13' lat='{LAT + 0.0001}' lon='{lon(4)}'/>
  <node id='14' lat='{LAT + 0.0001}' lon='{lon(4) + 0.0002}'/>
  <way id='101'><nd ref='1'/><nd ref='2'/><nd ref='3'/><tag k='highway' v='primary'/></way>
  <way id='102'><nd ref='5'/><nd ref='4'/><nd ref='3'/><tag k='highway' v='primary'/></way>
  <way id='103'><nd ref='5'/><nd ref='6'/><tag k='highway' v='primary'/></way>
  <way id='301'><nd ref='11'/><nd ref='12'/><tag k='public_transport' v='platform'/><tag k='name' v='Quai A'/></way>
  <way id='302'><nd ref='13'/><nd ref='14'/><tag k='public_transport' v='platform'/><tag k='name' v='Quai B'/></way>
  <relation id='201'>
    <member type='node' ref='1' role='stop'/>
    <member type='way' ref='301' role='platform'/>
    <member type='node' ref='4' role='stop'/>
    <member type='node' ref='6' role='stop_exit_only'/>
    <member type='way' ref='101' role=''/>
    <member type='way' ref='102' role=''/>
    <member type='way' ref='103' role=''/>
    <tag k='type' v='route'/><tag k='route' v='bus'/><tag k='name' v='Bus 1: Gare => Port'/>
    <tag k='from' v='Gare'/><tag k='to' v='Port'/><tag k='interval' v='00:10'/>
  </relation>
  <relation id='202'>
    <member type='node' ref='6' role='stop_entry_only'/>
    <member type='node' ref='4' role='stop'/>
    <member type='node' ref='1' role='stop'/>
    <member type='way' ref='103' role=''/>
    <member type='way' ref='102' role=''/>
    <member type='way' ref='101' role=''/>
    <tag k='type' v='route'/><tag k='route' v='bus'/><tag k='ref' v='1b'/>
  </relation>
  <relation id='203'>
    <member type='node' ref='1' role='stop'/>
    <member type='node' ref='6' role='stop'/>
    <member type='way' ref='999' role=''/>
    <tag k='type' v='route'/><tag k='route' v='tram'/><tag k='ref' v='T1'/>
  </relation>
  <relation id='204'>
    <member type='node' ref='4' role='stop'/>
    <tag k='type' v='route'/><tag k='route' v='subway'/>
  </relation>
  <relation id='205'>
    <member type='way' ref='101' role=''/>
    <tag k='type' v='route'/><tag k='route' v='hiking'/>
  </relation>
  <relation id='206'>
    <member type='way' ref='301' role='platform'/>
    <member type='way' ref='302' role='platform_exit_only'/>
    <member type='way' ref='101' role=''/>
    <member type='way' ref='102' role=''/>
    <member type='way' ref='103' role=''/>
    <tag k='type' v='route'/><tag k='route' v='bus'/><tag k='ref' v='2'/>
  </relation>
  <relation id='400'>
    <member type='relation' ref='201' role=''/>
    <member type='relation' ref='202' role=''/>
    <tag k='type' v='route_master'/><tag k='route_master' v='bus'/><tag k='ref' v='1'/>
    <tag k='name' v='Line 1'/><tag k='operator' v='Muvitarra'/>
  </relation>
  <relation id='401'>
    <member type='relation' ref='205' role=''/>
    <tag k='type' v='route_master'/><tag k='route_master' v='hiking'/>
  </relation>
</osm>
"""


@pytest.fixture
def transit_file(tmp_path):
    path = tmp_path / "transit.osm"
    path.write_text(TRANSIT_OSM)
    return path


@pytest.fixture
def raw(transit_file):
    return Transportation().apply_file(transit_file)


@pytest.fixture
def projected(raw):
    return raw.process(epsg=2154)


def projected_points(lons, lats=None):
    lats = [LAT] * len(lons) if lats is None else lats
    return gpd.GeoSeries(gpd.points_from_xy(lons, lats), crs=4326).to_crs(2154)


# ---------------------------------------------------------------------------
# parse_interval
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("15", 900.0), ("01:30", 5400.0), ("00:05:30", 330.0), (" 10 ", 600.0), (5, 300.0),
])
def test_parse_interval(value, expected):
    assert parse_interval(value) == expected


@pytest.mark.parametrize("value", [None, "", "10-15", "Mo-Fr 10:00", "abc", "1:2:3:4"])
def test_parse_interval_invalid(value):
    assert np.isnan(parse_interval(value))


# ---------------------------------------------------------------------------
# chain_ways
# ---------------------------------------------------------------------------

def way(refs, coords=None):
    coords = coords if coords is not None else [(float(r), 0.0) for r in refs]
    return {"refs": refs, "coords": coords}


def test_chain_ways_reorients_reversed_ways():
    parts = chain_ways([way([1, 2, 3]), way([5, 4, 3]), way([5, 6])])
    assert len(parts) == 1
    assert parts[0][0] == [1, 2, 3, 4, 5, 6]


def test_chain_ways_reverses_first_way():
    parts = chain_ways([way([3, 2, 1]), way([3, 4])])
    assert parts[0][0] == [1, 2, 3, 4]


def test_chain_ways_gap_makes_new_part():
    parts = chain_ways([way([1, 2]), way([7, 8]), way([9, 8])])
    assert [p[0] for p in parts] == [[1, 2], [7, 8, 9]]


def test_chain_ways_single_and_empty():
    assert chain_ways([]) == []
    assert chain_ways([way([2, 1])])[0][0] == [2, 1]


def test_chain_ways_roundabout_follows_drawing_direction():
    # approach 1 -> 10, roundabout 10-11-12-13-10 drawn counter-clockwise, exit at 12 -> 20
    ring = way([10, 11, 12, 13, 10])
    parts = chain_ways([way([1, 10]), ring, way([12, 20])])
    assert parts[0][0] == [1, 10, 11, 12, 20]


def test_chain_ways_roundabout_entry_not_at_ring_start():
    ring = way([10, 11, 12, 13, 10])
    parts = chain_ways([way([1, 12]), ring, way([10, 30])])
    assert parts[0][0] == [1, 12, 13, 10, 30]


def test_chain_ways_first_way_oriented_towards_roundabout():
    ring = way([10, 11, 12, 13, 10])
    parts = chain_ways([way([11, 1]), ring, way([13, 2])])
    assert parts[0][0] == [1, 11, 12, 13, 2]


def test_chain_ways_roundabout_last():
    parts = chain_ways([way([1, 10]), way([10, 11, 12, 10])])
    assert parts[0][0] == [1, 10, 11, 12, 10]


# ---------------------------------------------------------------------------
# Transportation reading
# ---------------------------------------------------------------------------

def test_invalid_mode():
    with pytest.raises(ValueError):
        Transportation(modes=("bus", "rocket"))


def test_apply_file_collects_only_transport(raw):
    assert set(raw.relations) == {201, 202, 203, 204, 206}
    assert set(raw.masters) == {400}
    assert 999 not in raw.ways
    assert {101, 102, 103, 301, 302} <= set(raw.ways)
    assert raw.nodes[1]["name"] == "Gare"


def test_mode_filter(transit_file):
    transport = Transportation(modes=("tram",)).apply_file(transit_file).process(epsg=2154)
    assert list(transport.routes.index) == [203]
    assert transport.route_masters().empty


def test_routes_table_unprojected(raw):
    raw.process(project_to_meters=False)
    routes = raw.routes
    assert raw.projection == 4326 and routes.crs.to_epsg() == 4326
    assert raw.transit_edges is None
    assert set(routes.index) == {201, 202, 203, 206}  # 204 has one stop and no way
    r201 = routes.loc[201]
    assert r201["mode"] == "bus" and r201["ref"] == "1"  # ref inherited from the route master
    assert r201["operator"] == "Muvitarra" and r201["from"] == "Gare"
    assert r201["route_master_id"] == 400 and r201["headway"] == 600.0
    assert r201["geometry_source"] == "ways"
    expected = [(lon(k), LAT) for k in range(6)]
    np.testing.assert_allclose(np.array(r201.geometry.coords), np.array(expected))
    np.testing.assert_allclose(np.array(routes.loc[202].geometry.coords), np.array(expected[::-1]))
    assert routes.loc[202, "ref"] == "1b"  # own tag wins over route master
    assert np.isnan(routes.loc[202, "headway"])
    assert routes.loc[203, "geometry_source"] == "stops"
    assert np.isnan(routes.loc[203, "route_master_id"])
    assert routes["length"].isna().all()


def test_stops_table(projected):
    stops = projected.stops
    s201 = stops[stops.route_id == 201].sort_values("sequence")
    assert s201.stop_id.tolist() == [1, 4, 6]  # stop members win over platforms
    assert s201.role.tolist() == ["stop", "stop", "stop_exit_only"]
    assert s201.name.tolist() == ["Gare", "Mairie", "Port"]
    s206 = stops[stops.route_id == 206].sort_values("sequence")
    assert s206.stop_id.tolist() == [-301, -302]  # platform ways get negated ids
    assert s206.role.tolist() == ["platform", "platform_exit_only"]
    assert s206.name.tolist() == ["Quai A", "Quai B"]


def test_stop_distances_along_route(projected):
    stops = projected.stops
    s201 = stops[stops.route_id == 201].sort_values("sequence")
    pts = projected_points([lon(0), lon(3), lon(5)])
    expected = [0.0, pts.iloc[0].distance(pts.iloc[1]), pts.iloc[0].distance(pts.iloc[2])]
    np.testing.assert_allclose(s201["distance_along"].to_numpy(), expected, rtol=1e-6, atol=1e-6)
    s202 = stops[stops.route_id == 202].sort_values("sequence")
    assert s202["distance_along"].is_monotonic_increasing


def test_routes_projected_length(projected):
    routes = projected.routes
    assert projected.projection == 2154 and routes.crs.to_epsg() == 2154
    pts = projected_points([lon(0), lon(5)])
    assert routes.loc[201, "length"] == pytest.approx(pts.iloc[0].distance(pts.iloc[1]), rel=1e-6)


def test_transit_edges(projected):
    edges = projected.transit_edges
    e201 = edges[edges.route_id == 201].sort_values("sequence")
    assert list(zip(e201.u, e201.v)) == [(1, 4), (4, 6)]
    assert e201.u_role.tolist() == ["stop", "stop"]
    assert (edges.layer == "transit").all()
    assert e201.v_role.tolist() == ["stop", "stop_exit_only"]
    assert e201.length.sum() == pytest.approx(projected.routes.loc[201, "length"], rel=1e-6)
    np.testing.assert_allclose(e201.travel_time, e201.length / (20 / 3.6))
    assert (e201.headway == 600.0).all() and (e201.ref == "1").all()
    np.testing.assert_allclose(e201.length, e201.geometry.length)
    # the segment geometry follows the route between the two stops
    first = e201.iloc[0].geometry
    assert len(first.coords) == 4
    e203 = edges[edges.route_id == 203]
    assert list(zip(e203.u, e203.v)) == [(1, 6)]
    np.testing.assert_allclose(e203.travel_time, e203.length / (DEFAULT_SPEEDS_KMH["tram"] / 3.6))
    assert edges.crs.to_epsg() == 2154


def test_custom_speeds(transit_file):
    transport = Transportation(speeds={"bus": 36.0}).apply_file(transit_file).process(epsg=2154)
    e = transport.transit_edges
    np.testing.assert_allclose(e.loc[e["mode"] == "bus", "travel_time"], e.loc[e["mode"] == "bus", "length"] / 10.0)


def test_default_projection_is_metric(raw):
    raw.process()
    assert raw.projection != 4326
    assert raw.routes.crs.is_projected
    assert raw.transit_edges is not None


def test_route_masters_and_physical_stops(projected):
    masters = projected.route_masters()
    assert masters.loc[400, "n_routes"] == 2 and masters.loc[400, "name"] == "Line 1"
    physical = projected.physical_stops()
    assert physical.loc[1, "n_routes"] == 3  # 201, 202, 203
    assert physical.loc[1, "name"] == "Gare"
    assert len(physical) == 5  # 1, 4, 6, -301, -302


def test_physical_stops_requires_process(raw):
    with pytest.raises(RuntimeError):
        raw.physical_stops()


def test_empty_file(tmp_path):
    path = tmp_path / "empty.osm"
    path.write_text("<?xml version='1.0' encoding='UTF-8'?><osm version='0.6'></osm>")
    transport = Transportation().apply_file(path).process()
    assert transport.routes.empty and transport.stops.empty
    assert transport.projection == 4326 and transport.transit_edges is None


# ---------------------------------------------------------------------------
# transit_edges_from_routes on hand-built tables
# ---------------------------------------------------------------------------

def hand_tables(geometry, stop_points, stop_ids, mode="bus", distances=None):
    routes = gpd.GeoDataFrame({"route_id": [1], "mode": [mode], "ref": ["X"], "name": ["x"], "headway": [np.nan]},
                              geometry=[geometry], crs=2154).set_index("route_id")
    stops = gpd.GeoDataFrame({"route_id": 1, "sequence": range(len(stop_ids)), "stop_id": stop_ids,
                              "role": "stop", "name": None}, geometry=[Point(p) for p in stop_points], crs=2154)
    if distances is None:
        from policosm.classes.transportation import Transportation as T

        stops["distance_along"] = T._distances_along(routes, stops)
    else:
        stops["distance_along"] = distances
    return routes, stops


def test_out_and_back_loop_keeps_stop_order():
    line = LineString([(0, 0), (1000, 0), (0, 0)])
    routes, stops = hand_tables(line, [(0, 0), (1000, 0), (0, 0)], [1, 2, 1])
    np.testing.assert_allclose(stops["distance_along"], [0.0, 1000.0, 2000.0])
    edges = transit_edges_from_routes(routes, stops)
    assert list(zip(edges.u, edges.v)) == [(1, 2), (2, 1)]
    np.testing.assert_allclose(edges.length, [1000.0, 1000.0])
    np.testing.assert_allclose(edges.travel_time, [180.0, 180.0])


def test_multilinestring_route_and_repeated_stop():
    line = MultiLineString([[(0, 0), (100, 0)], [(200, 0), (300, 0)]])
    routes, stops = hand_tables(line, [(0, 0), (0, 0), (300, 0)], [1, 1, 3])
    edges = transit_edges_from_routes(routes, stops)
    assert list(zip(edges.u, edges.v)) == [(1, 3)]  # consecutive identical stops are skipped
    assert edges.length.iloc[0] == pytest.approx(300.0)  # gap bridged by a straight segment


def test_degenerate_distances_fall_back_to_straight_segment():
    line = LineString([(0, 0), (100, 0)])
    routes, stops = hand_tables(line, [(50, 10), (0, 0)], [1, 2], distances=[50.0, 50.0])
    edges = transit_edges_from_routes(routes, stops, speeds={"bus": 3.6})
    assert edges.geometry.iloc[0].equals(LineString([(50, 10), (0, 0)]))
    assert edges.travel_time.iloc[0] == pytest.approx(edges.length.iloc[0])


def test_stop_beyond_route_end():
    line = LineString([(0, 0), (100, 0)])
    routes, stops = hand_tables(line, [(0, 0), (100, 0), (150, 0)], [1, 2, 3])
    np.testing.assert_allclose(stops["distance_along"], [0.0, 100.0, 100.0])


def test_unknown_route_and_invalid_speed():
    routes, stops = hand_tables(LineString([(0, 0), (100, 0)]), [(0, 0), (100, 0)], [1, 2])
    stops_other = stops.assign(route_id=99)
    assert transit_edges_from_routes(routes, stops_other).empty
    with pytest.raises(ValueError):
        transit_edges_from_routes(routes, stops, speeds={"bus": 0})
    other_mode = routes.assign(mode="hovercraft")
    edges = transit_edges_from_routes(other_mode, stops)
    assert edges.travel_time.iloc[0] == pytest.approx(100.0 / (DEFAULT_SPEEDS_KMH["bus"] / 3.6))


# ---------------------------------------------------------------------------
# real extract
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_ajaccio_extract_does_not_crash(data_dir):
    transport = Transportation().apply_file(data_dir / "ajaccio-extract.osm").process(epsg=2154)
    assert transport.routes.index.isin(list(transport.relations)).all()
    assert (transport.transit_edges.travel_time >= 0).all()
    assert transport.stops["distance_along"].ge(0).all()
