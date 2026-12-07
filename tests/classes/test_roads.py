import importlib.util
import sys
import types
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
from pyproj import Transformer

from policosm.classes import roads as roads_module
from policosm.classes.roads import (EDGE_COLUMNS, Roads, get_motorcar, get_structure, resolve_highway,
                                   traffic_control)

_spec = importlib.util.spec_from_file_location('roads_osm_fixture', Path(__file__).with_name('_osm_fixture.py'))
_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture)
write_osm = _fixture.write_osm

DATA = Path(__file__).parents[1] / 'data'

# three aligned nodes in Paris, ~74 m apart, plus an unrelated POI node
NODES = {1: (2.350, 48.850), 2: (2.351, 48.850), 3: (2.352, 48.850), 9: (2.36, 48.86, {'amenity': 'cafe'})}


def parse(path, **kwargs):
    project = kwargs.pop('project', {})
    roads = Roads(**kwargs)
    roads.apply_file(path)
    edges, nodes = roads.osm_to_dataframes(**project)
    return roads, edges, nodes


def edge(edges, osm_id):
    return edges.loc[osm_id]


# ---------------------------------------------------------------- helpers

@pytest.mark.parametrize('tags, expected', [
    ({'highway': 'primary'}, 'primary'),
    ({'foot': 'yes'}, 'pedestrian'),
    ({'foot': 'no', 'bicycle': 'designated'}, 'cycleway'),   # old code returned nothing here
    ({'bicycle': 'yes'}, 'cycleway'),
    ({'pedestrian': 'yes'}, 'footway'),
    ({'pedestrian': 'no'}, None),
    ({'building': 'yes'}, None),
])
def test_resolve_highway(tags, expected):
    assert resolve_highway(tags) == expected


@pytest.mark.parametrize('tags, highway, expected', [
    ({}, 'residential', True),
    ({}, 'footway', False),
    ({'access': 'private'}, 'residential', False),
    ({'motor_vehicle': 'no'}, 'residential', False),
    ({'motorcar': 'yes'}, 'footway', True),
    ({'access': 'yes'}, 'footway', False),
])
def test_get_motorcar(tags, highway, expected):
    assert get_motorcar(tags, highway, 'fra') is expected


@pytest.mark.parametrize('tags, expected', [
    ({'highway': 'traffic_signals'}, 'traffic_signals'),
    ({'highway': 'stop'}, 'stop'),
    ({'highway': 'give_way'}, 'give_way'),
    ({'highway': 'mini_roundabout'}, 'mini_roundabout'),
    ({'highway': 'crossing', 'crossing': 'traffic_signals'}, 'traffic_signals'),
    ({'highway': 'crossing', 'crossing:signals': 'yes'}, 'traffic_signals'),
    ({'highway': 'crossing', 'crossing': 'uncontrolled'}, None),
    ({'highway': 'street_lamp'}, None),
    ({}, None),
])
def test_traffic_control(tags, expected):
    assert traffic_control(tags) == expected


@pytest.mark.parametrize('tags, expected', [
    ({}, (False, False)), ({'bridge': 'yes'}, (True, False)), ({'bridge': 'viaduct'}, (True, False)),
    ({'bridge': 'no'}, (False, False)), ({'tunnel': 'yes'}, (False, True)),
    ({'tunnel': 'building_passage'}, (False, False)), ({'tunnel': 'no', 'bridge': 'yes'}, (True, False)),
])
def test_get_structure(tags, expected):
    assert get_structure(tags) == expected


def test_bridges_and_tunnels_in_edge_table(write_osm):
    nodes = {1: (2.350, 48.850), 2: (2.351, 48.850), 3: (2.352, 48.850), 4: (2.353, 48.850)}
    ways = [(100, [1, 2], {'highway': 'residential', 'bridge': 'yes'}),
            (101, [2, 3], {'highway': 'residential', 'tunnel': 'yes', 'oneway': 'yes'}),
            (102, [3, 4], {'highway': 'residential'})]
    edges = parse(write_osm(nodes=nodes, ways=ways), directed=True, country_iso3='fra')[1]
    assert edges.loc[['100-0', '100-0-r'], 'bridge'].all() and not edges.loc['100-0', 'tunnel']
    assert edges.loc[['101-0', '101-0-f'], 'tunnel'].all()  # the contraflow foot arc is in the tunnel too
    assert not edges.loc['102-0', ['bridge', 'tunnel']].any()
    assert edges['bridge'].dtype == bool and edges['tunnel'].dtype == bool


def test_node_controls_in_node_table(write_osm):
    nodes = {1: (2.350, 48.850), 2: (2.351, 48.850, {'highway': 'traffic_signals'}),
             3: (2.352, 48.850, {'highway': 'crossing', 'crossing': 'traffic_signals'}),
             9: (2.36, 48.86, {'highway': 'stop'})}  # not on a road: not in the node table
    path = write_osm(nodes=nodes, ways=[(100, [1, 2, 3], {'highway': 'residential'})])
    roads, _, table = parse(path, country_iso3='fra')
    assert table.loc[2, 'control'] == 'traffic_signals' and table.loc[3, 'control'] == 'traffic_signals'
    assert table.loc[1, 'control'] is None and 9 not in table.index
    assert roads.node_controls[9] == 'stop'


def test_steps_are_for_pedestrians_only(write_osm):
    path = write_osm(nodes=NODES, ways=[(100, [1, 2, 3], {'highway': 'steps'})])
    _, edges, _ = parse(path, country_iso3='fra', level_lower_bound=0)
    assert edges.foot.all() and not edges.motorcar.any()


def test_tag_parsers_are_reexported():
    for name in ('get_width_from_tag', 'get_width', 'get_one_way', 'get_lanes', 'get_foot', 'get_max_speed'):
        assert hasattr(roads_module, name)


# ---------------------------------------------------------------- undirected

def test_undirected_two_way_street(write_osm):
    path = write_osm(nodes=NODES, ways=[(100, [1, 2, 3], {'highway': 'residential', 'maxspeed': '30',
                                                          'lanes': '3'})])
    roads, edges, nodes = parse(path, country_iso3='fra')
    assert list(edges.index) == ['100-0', '100-1']
    assert edges.index.name == 'osm_id'
    assert list(edges.columns) == EDGE_COLUMNS[1:] + ['layer', 'geometry']
    first = edge(edges, '100-0')
    assert (first.u, first.v) == (1, 2)
    assert first.highway == 'residential' and first.level == 3 and not first.one_way
    assert first.lanes == 3.0 and first.width == 9.0 and first.max_speed == 30
    assert first.foot and first.foot_safety == 1 and first.motorcar and first.bicycle
    # only road nodes are kept, in WGS84 columns
    assert sorted(nodes.index) == [1, 2, 3]
    assert nodes.loc[2, 'longitude'] == pytest.approx(2.351)
    # geometry projected with the automatic CRS (CC49 for Paris) and oriented u -> v
    assert roads.projection == 3949 and edges.crs.to_epsg() == 3949
    to_cc49 = Transformer.from_crs(4326, 3949, always_xy=True)
    x1, y1 = to_cc49.transform(2.350, 48.850)
    x2, y2 = to_cc49.transform(2.351, 48.850)
    assert first.geometry.coords[0] == pytest.approx((x1, y1))
    assert first.geometry.coords[-1] == pytest.approx((x2, y2))
    assert first.geometry.length == pytest.approx(np.hypot(x2 - x1, y2 - y1))
    assert edges.dtypes['u'] == np.int64 and edges.dtypes['one_way'] == bool


def test_undirected_bicycle_combines_directions(write_osm):
    path = write_osm(nodes=NODES, ways=[(100, [1, 2], {'highway': 'residential', 'oneway': 'yes',
                                                       'cycleway:left': 'opposite_lane', 'oneway:bicycle': 'no'})])
    _, edges, _ = parse(path, country_iso3='fra')
    row = edge(edges, '100-0')
    assert row.one_way and row.bicycle and row.bicycle_safety >= 2


def test_projection_options(write_osm):
    path = write_osm(nodes=NODES, ways=[(100, [1, 2], {'highway': 'residential'})])
    roads, edges, nodes = parse(path, project={'project_overwrite_epsg': 2154})
    assert roads.projection == 2154 and edges.crs.to_epsg() == 2154 and nodes.crs.to_epsg() == 2154
    _, edges, nodes = parse(path, project={'project_to_meters': False})
    assert edges.crs.to_epsg() == 4326
    assert edges.geometry.iloc[0].coords[0] == pytest.approx((2.350, 48.850))


def test_level_bounds_and_non_roads(write_osm):
    ways = [
        (100, [1, 2], {'highway': 'construction'}),
        (101, [2, 3], {'highway': 'footway'}),
        (102, [1, 3], {'building': 'yes'}),
        (103, [3, 1], {'highway': 'steps'}),
    ]
    path = write_osm(nodes=NODES, ways=ways)
    _, edges, _ = parse(path)
    assert sorted(edges.index) == ['101-0']
    _, edges, _ = parse(path, level_lower_bound=3)
    assert len(edges) == 0
    _, edges, _ = parse(path, level_lower_bound=0, level_upper_bound=1)
    assert sorted(edges.index) == ['100-0', '103-0']


def test_inferred_highway_from_foot(write_osm):
    path = write_osm(nodes=NODES, ways=[(100, [1, 2], {'foot': 'yes', 'surface': 'gravel'})])
    _, edges, _ = parse(path)
    row = edge(edges, '100-0')
    assert row.highway == 'pedestrian' and row.foot and row.foot_safety == 2 and not row.motorcar


def test_duplicate_consecutive_nodes_and_missing_nodes(write_osm):
    path = write_osm(nodes=NODES, ways=[(100, [1, 1, 2, 77, 3], {'highway': 'residential'})])
    roads, edges, _ = parse(path)
    # 1-1 is skipped, node 77 does not exist: its segments are skipped, 2-3 becomes one segment
    assert roads.skipped_locations == 1
    assert [(r.u, r.v) for r in edges.itertuples()] == [(1, 2), (2, 3)]


def test_empty_extract(write_osm):
    path = write_osm(nodes=NODES, ways=[(100, [1, 2], {'building': 'yes'})])
    roads, edges, nodes = parse(path)
    assert len(edges) == 0 and len(nodes) == 0
    assert list(edges.columns) == EDGE_COLUMNS[1:] + ['layer', 'geometry']
    _, edges, nodes = parse(path, project={'project_overwrite_epsg': 2154})
    assert edges.crs.to_epsg() == 2154


# ---------------------------------------------------------------- directed

def test_directed_two_way(write_osm):
    path = write_osm(nodes=NODES, ways=[(100, [1, 2, 3], {'highway': 'residential'})])
    _, edges, _ = parse(path, directed=True, country_iso3='fra')
    assert sorted(edges.index) == ['100-0', '100-0-r', '100-1', '100-1-r']
    reverse = edge(edges, '100-0-r')
    assert (reverse.u, reverse.v) == (2, 1)
    assert reverse.geometry.coords[0] == edge(edges, '100-0').geometry.coords[-1]


def test_directed_one_way_adds_contraflow_foot(write_osm):
    path = write_osm(nodes=NODES, ways=[(100, [1, 2], {'highway': 'residential', 'oneway': 'yes'})])
    _, edges, _ = parse(path, directed=True, country_iso3='fra')
    assert sorted(edges.index) == ['100-0', '100-0-f']
    main, foot = edge(edges, '100-0'), edge(edges, '100-0-f')
    assert (main.u, main.v) == (1, 2) and main.one_way
    assert (foot.u, foot.v) == (2, 1)
    assert foot.highway == 'footway' and foot.foot and not foot.motorcar and not foot.bicycle
    assert foot.bicycle_safety == -1 and foot.max_speed == 6 and foot.width == 1.5


def test_directed_one_way_contraflow_cycle(write_osm):
    tags = {'highway': 'residential', 'oneway': 'yes', 'oneway:bicycle': 'no', 'cycleway': 'opposite_lane'}
    path = write_osm(nodes=NODES, ways=[(100, [1, 2], tags)])
    _, edges, _ = parse(path, directed=True, country_iso3='fra')
    assert sorted(edges.index) == ['100-0', '100-0-b', '100-0-f']
    cycle = edge(edges, '100-0-b')
    assert (cycle.u, cycle.v) == (2, 1)
    assert cycle.highway == 'cycleway' and cycle.bicycle and not cycle.foot and cycle.bicycle_safety >= 1


def test_directed_reversed_one_way(write_osm):
    path = write_osm(nodes=NODES, ways=[(100, [1, 2], {'highway': 'residential', 'oneway': '-1'})])
    _, edges, _ = parse(path, directed=True, country_iso3='fra')
    main = edge(edges, '100-0')
    assert (main.u, main.v) == (2, 1)
    assert main.geometry.coords[0] == edge(edges, '100-0-f').geometry.coords[-1]
    assert (edge(edges, '100-0-f').u, edge(edges, '100-0-f').v) == (1, 2)


def test_directed_roundabout_and_motorway(write_osm):
    ways = [(100, [1, 2], {'highway': 'tertiary', 'junction': 'roundabout'}),
            (200, [2, 3], {'highway': 'motorway'})]
    path = write_osm(nodes=NODES, ways=ways)
    _, edges, _ = parse(path, directed=True, country_iso3='fra')
    assert edge(edges, '100-0').one_way
    motorway = edges.loc[edges.highway == 'motorway']
    assert list(motorway.index) == ['200-0']          # no foot, no cycle contraflow
    row = motorway.iloc[0]
    assert row.level == 8 and not row.foot and row.foot_safety == -1 and not row.bicycle and row.motorcar


def test_country_rules(write_osm):
    path = write_osm(nodes=NODES, ways=[(100, [1, 2], {'highway': 'trunk'})])
    _, edges, _ = parse(path, country_iso3='usa')
    assert edge(edges, '100-0').width == pytest.approx(7.4)
    _, edges, _ = parse(path, country_iso3='fra')
    assert edge(edges, '100-0').width == pytest.approx(6.0)


# ---------------------------------------------------------------- filters & simplification

def test_filters(write_osm):
    ways = [(100, [1, 2], {'highway': 'residential'}), (101, [2, 3], {'highway': 'cycleway'}),
            (102, [3, 1], {'highway': 'footway'})]
    roads, _, _ = parse(write_osm(nodes=NODES, ways=ways), country_iso3='fra')
    assert list(roads.motorcar_ways_only().index) == ['100-0']
    assert list(roads.motocar_ways_only().index) == ['100-0']
    assert sorted(roads.bicycle_ways_only().index) == ['100-0', '101-0']
    assert sorted(roads.foot_ways_only().index) == ['100-0', '102-0']


def test_methods_require_dataframes():
    roads = Roads()
    with pytest.raises(RuntimeError):
        roads.foot_ways_only()
    with pytest.raises(RuntimeError):
        roads.processing_simplify()


@pytest.mark.parametrize('directed, expected', [(False, 'undirected'), (True, 'directed')])
def test_processing_simplify_dispatch(write_osm, monkeypatch, directed, expected):
    calls = []

    def fake(kind):
        def run(df):
            calls.append(kind)
            out = gpd.GeoDataFrame(df.reset_index(drop=True), geometry='geometry', crs=None)
            out.index.name = 'edge_id'
            return out
        return run

    module = types.ModuleType('policosm.geoNetworks.simplify')
    module.simplify_undirected_as_dataframe = fake('undirected')
    module.simplify_directed_as_dataframe = fake('directed')
    monkeypatch.setitem(sys.modules, 'policosm.geoNetworks.simplify', module)
    roads, edges, _ = parse(write_osm(nodes=NODES, ways=[(100, [1, 2, 3], {'highway': 'residential'})]),
                            directed=directed)
    result = roads.processing_simplify()
    assert calls == [expected]
    assert result.crs == edges.crs  # CRS restored when the simplifier drops it
    assert roads.dfe is result


def test_processing_simplify_real(write_osm):
    try:
        from policosm.geoNetworks.simplify import simplify_undirected_as_dataframe  # noqa: F401
    except Exception as error:  # pragma: no cover - module owned by another work stream
        pytest.skip(f'simplify module unavailable: {error}')
    roads, _, _ = parse(write_osm(nodes=NODES, ways=[(100, [1, 2, 3], {'highway': 'residential'})]))
    simplified = roads.processing_simplify()
    assert len(simplified) == 1
    row = simplified.iloc[0]
    assert {row.u, row.v} == {1, 3} and len(row.geometry.coords) == 3


# ---------------------------------------------------------------- bundled extracts

@pytest.mark.integration
@pytest.mark.parametrize('name', ['fake-city', 'miribel-extract', 'ajaccio-extract', 'minimal-example'])
@pytest.mark.parametrize('directed', [False, True])
def test_bundled_extracts(name, directed):
    roads, edges, nodes = parse(DATA / f'{name}.osm', directed=directed, country_iso3='fra')
    assert len(edges) > 0
    assert edges.crs.is_projected
    assert not edges.geometry.is_empty.any() and edges.geometry.notna().all()
    assert set(edges.u).union(edges.v) <= set(nodes.index)
    assert edges.index.is_unique
    if directed:
        undirected = parse(DATA / f'{name}.osm', country_iso3='fra')[1]
        assert len(edges) >= len(undirected)
