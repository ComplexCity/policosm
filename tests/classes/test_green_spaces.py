import importlib.util
from pathlib import Path

import pytest

from policosm.classes.green_spaces import GREEN_CATEGORIES, GREEN_TAGS, GreenSpaces, green_category

_spec = importlib.util.spec_from_file_location('green_osm_fixture', Path(__file__).with_name('_osm_fixture.py'))
_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture)
write_osm = _fixture.write_osm

DATA = Path(__file__).parents[1] / 'data'

NODES = {
    1: (2.350, 48.850), 2: (2.351, 48.850), 3: (2.351, 48.851), 4: (2.350, 48.851),
    5: (2.360, 48.850), 6: (2.361, 48.850), 7: (2.361, 48.851), 8: (2.360, 48.851),
    20: (2.370, 48.850, {'natural': 'tree', 'genus': 'Platanus', 'species': 'Platanus x hispanica',
                         'leaf_type': 'broadleaved', 'leaf_cycle': 'deciduous', 'height': '18 m',
                         'circumference': '1,9', 'diameter_crown': '12', 'denotation': 'avenue_tree'}),
    21: (2.371, 48.850), 22: (2.372, 48.850),
    23: (2.373, 48.850, {'amenity': 'bench'}),
    24: (2.374, 48.850, {'natural': 'shrub', 'taxon': 'Buxus'}),
    25: (2.375, 48.850, {'landuse': 'flowerbed'}),
    30: (2.380, 48.850), 31: (2.381, 48.850), 32: (2.381, 48.851), 33: (2.380, 48.851),
}


@pytest.mark.parametrize('tags, expected', [
    ({'leisure': 'park'}, ('park', 'leisure', 'park')),
    ({'landuse': 'forest'}, ('tree_cover', 'landuse', 'forest')),
    ({'natural': 'wood'}, ('tree_cover', 'natural', 'wood')),
    ({'natural': 'scrub'}, ('scrub', 'natural', 'scrub')),
    ({'natural': 'wetland'}, ('wetland', 'natural', 'wetland')),
    ({'landuse': 'vineyard'}, ('cultivated', 'landuse', 'vineyard')),
    ({'landuse': 'meadow'}, ('grass', 'landuse', 'meadow')),
    ({'barrier': 'hedge'}, ('scrub', 'barrier', 'hedge')),
    ({'leisure': 'garden', 'landuse': 'grass'}, ('park', 'leisure', 'garden')),   # leisure wins
    ({'landuse': 'grass', 'natural': 'wood'}, ('grass', 'landuse', 'grass')),     # landuse before natural
    ({'landuse': 'flowerbed'}, ('flowers', 'landuse', 'flowerbed')),
    ({'landcover': 'trees'}, ('tree_cover', 'landcover', 'trees')),
    ({'natural': 'shrubbery'}, ('scrub', 'natural', 'shrubbery')),
    ({'leisure': 'golf_course'}, ('grass', 'leisure', 'golf_course')),
    ({'landuse': 'farmland'}, ('cultivated', 'landuse', 'farmland')),
    ({'natural': 'reedbed'}, ('wetland', 'natural', 'reedbed')),
    ({'landcover': 'grass', 'natural': 'wood'}, ('grass', 'landcover', 'grass')),  # landcover before natural
    ({'landuse': 'residential'}, None),
    ({}, None),
])
def test_green_category(tags, expected):
    assert green_category(tags) == expected


def test_every_category_is_documented():
    categories = {c for _, values in GREEN_TAGS for c in values.values()}
    assert categories == set(GREEN_CATEGORIES)


@pytest.fixture
def extract(write_osm):
    ways = [
        (100, [1, 2, 3, 4, 1], {'leisure': 'park', 'name': 'Square'}),
        (101, [5, 6, 7, 8, 5], {'natural': 'wood'}),
        (102, [21, 22], {'natural': 'tree_row'}),
        (103, [20, 21, 22], {'barrier': 'hedge'}),
        (104, [1, 2], {'highway': 'residential'}),
        (105, [5, 6, 7, 8, 5], {'barrier': 'hedge'}),      # closed hedge is a line, not an area
        (106, [30, 31, 32, 33, 30], {'barrier': 'hedge', 'area': 'yes'}),   # unless area=yes
        (107, [21, 22], {'highway': 'residential', 'tree_lined': 'both'}),
        (108, [22, 23], {'highway': 'residential', 'tree_lined': 'no'}),
        (109, [30, 31, 32, 33, 30], {'landcover': 'flowerbed', 'access': 'private'}),
    ]
    return write_osm(nodes=NODES, ways=ways)


def test_green_spaces(extract):
    handler = GreenSpaces()
    handler.apply_file(extract)
    gdf = handler.to_geodataframe()
    assert list(gdf.columns) == ['osm_id', 'osm_type', 'category', 'key', 'value', 'name', 'genus', 'species',
                                 'leaf_type', 'leaf_cycle', 'height', 'circumference', 'diameter_crown',
                                 'denotation', 'access', 'geometry']
    by_id = gdf.set_index(['osm_type', 'osm_id'])
    park = by_id.loc[('way', 100)]
    assert park.category == 'park' and park['name'] == 'Square' and park.geometry.geom_type == 'MultiPolygon'
    assert by_id.loc[('way', 101)].category == 'tree_cover'
    tree = by_id.loc[('node', 20)]
    assert tree.geometry.geom_type == 'Point' and tree.geometry.x == pytest.approx(2.370)
    assert (tree.genus, tree.species, tree.leaf_type, tree.leaf_cycle, tree.denotation) == (
        'Platanus', 'Platanus x hispanica', 'broadleaved', 'deciduous', 'avenue_tree')
    assert (tree.height, tree.circumference, tree.diameter_crown) == (18.0, 1.9, 12.0)
    shrub = by_id.loc[('node', 24)]
    assert shrub.category == 'scrub' and shrub.species == 'Buxus'
    assert by_id.loc[('node', 25)].category == 'flowers'       # area tag on a node: kept as a point
    assert by_id.loc[('way', 106)].geometry.geom_type == 'MultiPolygon'
    street = by_id.loc[('way', 107)]
    assert (street.category, street.key, street.value) == ('tree_cover', 'tree_lined', 'both')
    assert ('way', 108) not in by_id.index and ('way', 104) not in by_id.index
    flowers = by_id.loc[('way', 109)]
    assert flowers.category == 'flowers' and flowers.access == 'private'
    assert by_id.loc[('way', 102)].geometry.geom_type == 'LineString'
    assert by_id.loc[('way', 103)].category == 'scrub'
    assert by_id.loc[('way', 105)].geometry.geom_type == 'LineString'
    assert len(gdf) == 11


def test_polygons_only(extract):
    handler = GreenSpaces(points_and_lines=False)
    handler.apply_file(extract)
    gdf = handler.to_geodataframe(epsg=2154)
    assert sorted(gdf.osm_id) == [100, 101, 106, 109]
    assert gdf.crs.to_epsg() == 2154
    assert gdf.area.iloc[0] == pytest.approx(73.2 * 111.2, rel=0.05)


@pytest.mark.integration
def test_fake_city():
    handler = GreenSpaces()
    handler.apply_file(DATA / 'fake-city.osm')
    gdf = handler.to_geodataframe(project_to_meters=True)
    assert set(gdf.category) == {'tree_cover', 'park'}
    assert gdf.crs.is_projected
