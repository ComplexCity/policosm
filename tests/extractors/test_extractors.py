from pathlib import Path

import pytest

from policosm.extractors.buildings import buildings_polygons
from policosm.extractors.green_spaces import green_spaces
from policosm.extractors.roads import roads_network

DATA = Path(__file__).parents[1] / 'data'
NODES = {1: (2.350, 48.850), 2: (2.351, 48.850), 3: (2.352, 48.850), 4: (2.351, 48.851)}
WAYS = [
    (100, [1, 2, 3], {'highway': 'residential'}),
    (101, [2, 4], {'highway': 'footway'}),
    (102, [1, 2, 4, 1], {'building': 'yes'}),
    (103, [1, 2, 4, 1], {'leisure': 'park'}),
]


@pytest.fixture
def extract(write_osm):
    return write_osm(nodes=NODES, ways=WAYS)


def test_roads_network_defaults(extract):
    edges, nodes = roads_network(extract)
    assert sorted(edges.index) == ['100-0', '100-1', '101-0']
    assert edges.crs.to_epsg() == 3949 and nodes.crs.to_epsg() == 3949
    assert sorted(nodes.index) == [1, 2, 3, 4]


def test_roads_network_options(extract):
    edges, _ = roads_network(extract, directed=True, epsg=2154, level_bounds=(3, 8), country_iso3='fra')
    assert sorted(edges.index) == ['100-0', '100-0-r', '100-1', '100-1-r']
    assert edges.crs.to_epsg() == 2154
    edges, _ = roads_network(extract, project_to_meters=False)
    assert edges.crs.to_epsg() == 4326
    with pytest.raises(ValueError):
        roads_network(extract, level_bounds=(8, 2))


def test_roads_network_simplify(extract):
    pytest.importorskip('policosm.geoNetworks.simplify')
    edges, _ = roads_network(extract, simplify=True)
    # 1-2-3 is not a chain because node 2 also has the footway: nothing merges, but the schema changes
    assert 'path' in edges.columns and edges.index.name == 'edge_id'
    assert len(edges) == 3


def test_roads_network_simplify_empty(write_osm):
    edges, nodes = roads_network(write_osm(nodes=NODES, ways=WAYS[2:]), simplify=True)
    assert len(edges) == 0 and len(nodes) == 0


def test_buildings_polygons(extract):
    gdf = buildings_polygons(extract)
    assert list(gdf.osm_id) == [102] and gdf.crs.to_epsg() == 4326
    assert buildings_polygons(extract, project_to_meters=True).crs.to_epsg() == 3949
    assert buildings_polygons(extract, epsg=2154).crs.to_epsg() == 2154


def test_green_spaces(extract):
    gdf = green_spaces(extract)
    assert list(gdf.category) == ['park']
    assert green_spaces(extract, points_and_lines=False, epsg=3857).crs.to_epsg() == 3857
    assert green_spaces(extract, project_to_meters=True).crs.to_epsg() == 3949


@pytest.mark.integration
def test_bundled_miribel():
    edges, nodes = roads_network(DATA / 'miribel-extract.osm', country_iso3='fra')
    assert len(edges) == 26 and edges.crs.to_epsg() == 3946
    assert len(buildings_polygons(DATA / 'miribel-extract.osm')) == 40
