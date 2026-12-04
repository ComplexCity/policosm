import pandas as pd
import importlib.util
import math
from pathlib import Path

import pytest

from policosm.classes.buildings import Buildings, parse_height

_spec = importlib.util.spec_from_file_location('buildings_osm_fixture', Path(__file__).with_name('_osm_fixture.py'))
_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture)
write_osm = _fixture.write_osm

DATA = Path(__file__).parents[1] / 'data'

# outer square 1-2-3-4 (0.001 deg), inner square 5-6-7-8 (hole), separate square 11-14
NODES = {
    1: (2.350, 48.850), 2: (2.352, 48.850), 3: (2.352, 48.852), 4: (2.350, 48.852),
    5: (2.3505, 48.8505), 6: (2.3515, 48.8505), 7: (2.3515, 48.8515), 8: (2.3505, 48.8515),
    11: (2.360, 48.850), 12: (2.361, 48.850), 13: (2.361, 48.851), 14: (2.360, 48.851),
}


@pytest.mark.parametrize('raw, expected', [('12', 12.0), ('12,5 m', 12.5), ('40 ft', 12.192), ('tall', math.nan),
                                           (None, math.nan)])
def test_parse_height(raw, expected):
    assert parse_height(raw) == pytest.approx(expected, nan_ok=True)


def test_buildings_way_and_multipolygon(write_osm):
    ways = [
        (100, [11, 12, 13, 14, 11], {'building': 'house', 'height': '9,5 m', 'building:levels': '3'}),
        (101, [1, 2, 3, 4, 1], {}),
        (102, [5, 6, 7, 8, 5], {}),
        (103, [11, 12, 13, 14, 11], {'building': 'no'}),
        (104, [1, 2], {'highway': 'residential'}),
    ]
    relations = [(500, [('w', 101, 'outer'), ('w', 102, 'inner')],
                  {'type': 'multipolygon', 'building': 'school', 'amenity': 'school', 'height': 'unknown'})]
    handler = Buildings()
    handler.apply_file(write_osm(nodes=NODES, ways=ways, relations=relations))
    gdf = handler.to_geodataframe()
    assert list(gdf.columns) == ['osm_id', 'osm_type', 'building', 'amenity', 'height', 'levels', 'geometry']
    assert gdf.crs.to_epsg() == 4326
    house = gdf.loc[gdf.osm_id == 100].iloc[0]
    assert house.osm_type == 'way' and house.building == 'house' and house.height == 9.5 and house.levels == 3
    assert house.amenity is None or pd.isna(house.amenity)
    school = gdf.loc[gdf.osm_id == 500].iloc[0]
    assert school.osm_type == 'relation' and school.amenity == 'school' and math.isnan(school.height)
    assert school.geometry.geom_type == 'MultiPolygon'
    assert len(school.geometry.geoms[0].interiors) == 1
    assert school.geometry.area == pytest.approx(0.002 ** 2 - 0.001 ** 2)
    assert len(gdf) == 2
    assert handler.buildings is handler.records
    assert handler.getPolygons().equals(gdf)


def test_projection_and_reset(write_osm):
    handler = Buildings()
    handler.apply_file(write_osm(nodes=NODES, ways=[(100, [11, 12, 13, 14, 11], {'building': 'yes'})]))
    assert handler.to_geodataframe(project_to_meters=True).crs.to_epsg() == 3949
    projected = handler.to_geodataframe(epsg=2154)
    assert projected.crs.to_epsg() == 2154
    assert projected.area.iloc[0] == pytest.approx(73.2 * 111.2, rel=0.05)
    handler.reset()
    empty = handler.to_geodataframe(project_to_meters=True)
    assert len(empty) == 0 and empty.crs.to_epsg() == 4326


def test_unclosed_and_negative_levels(write_osm):
    ways = [(100, [11, 12, 13], {'building': 'yes'}),
            (101, [1, 2, 3, 4, 1], {'building': 'yes', 'building:levels': '-1'})]
    handler = Buildings()
    handler.apply_file(write_osm(nodes=NODES, ways=ways))
    gdf = handler.to_geodataframe()
    assert list(gdf.osm_id) == [101]
    assert math.isnan(gdf.levels.iloc[0])


def test_unsorted_file_is_handled(write_osm):
    nodes = dict(reversed(list(NODES.items())))
    handler = Buildings()
    handler.apply_file(write_osm(nodes=nodes, ways=[(100, [11, 12, 13, 14, 11], {'building': 'yes'})]))
    assert len(handler.records) == 1


def test_locations_are_always_resolved(write_osm):
    handler = Buildings()
    handler.apply_file(write_osm(nodes=NODES, ways=[(100, [11, 12, 13, 14, 11], {'building': 'yes'})]),
                       locations=False)
    assert len(handler.records) == 1


@pytest.mark.integration
@pytest.mark.parametrize('name, expected', [('fake-city', 3), ('miribel-extract', 40), ('ajaccio-extract', 40)])
def test_bundled_extracts(name, expected):
    handler = Buildings()
    handler.apply_file(DATA / f'{name}.osm')
    gdf = handler.to_geodataframe(project_to_meters=True)
    assert len(gdf) == expected
    assert gdf.geometry.is_valid.all() and (gdf.area > 0).all()
