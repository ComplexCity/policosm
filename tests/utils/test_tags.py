import math

import pytest

from policosm.utils.tags import (
    MAX_SPEED_ZONES,
    get_foot,
    get_lanes,
    get_max_speed,
    get_one_way,
    get_width,
    get_width_from_tag,
    parse_max_speed,
)


@pytest.mark.parametrize('raw, expected', [
    ('3', 3.0), ('3.5', 3.5), ('3,5', 3.5), ('3,5 m', 3.5), ('3.5m', 3.5), (' 4 M ', 4.0), ('.5', 0.5),
    ('2.5mtr', 2.5), ('2 mts', 2.0), ('2 mt', 2.0), ('2 mr', 2.0), ('2 ms', 2.0), ('7 meters', 7.0),
    ('350 cm', 3.5), ('12 ft', 12 * 0.3048), ("10'", 10 * 0.3048), ('10 feet', 3.048),
    ("10'6\"", 10 * 0.3048 + 6 * 0.0254), ('24"', 24 * 0.0254), ('0.1 km', 100.0), (5, 5.0),
])
def test_width_from_tag_parses_units(raw, expected):
    assert get_width_from_tag(raw) == pytest.approx(expected)


@pytest.mark.parametrize('raw', [None, '', '3-4', '3 to 4', '3 bis 4', '3~4', 'narrow', '3 parsecs', '0', '-2', 'm'])
def test_width_from_tag_rejects(raw):
    assert get_width_from_tag(raw) is None


def test_get_width_uses_tag_or_lane_defaults():
    assert get_width({'width': '7.5'}, 2, 3, 'fra') == 7.5
    # implausible tag is ignored
    assert get_width({'width': '500'}, 2, 3, 'fra') == 6.0
    assert get_width({'width': 'wide'}, 2, 3, 'fra') == 6.0
    assert get_width({}, 2, 7, 'usa') == pytest.approx(7.4)
    assert get_width({}, 2, 6, 'usa') == 6.0
    assert get_width({}, 2, 5, 'deu') == 7.0
    assert get_width({}, 1, 2, 'fra') == 1.5
    # a narrow tagged footway is kept (old code required width > 2 * lanes)
    assert get_width({'width': '1.2'}, 1, 2, 'fra') == 1.2


@pytest.mark.parametrize('tags, highway, expected', [
    ({'oneway': 'yes'}, 'residential', (True, False)),
    ({'oneway': 'true'}, 'residential', (True, False)),
    ({'oneway': '1'}, 'residential', (True, False)),
    ({'oneway': 'YES'}, 'residential', (True, False)),
    ({'oneway': 'no'}, 'motorway', (False, False)),
    ({'oneway': 'false'}, 'residential', (False, False)),
    ({'oneway': '0'}, 'residential', (False, False)),
    ({'oneway': '-1'}, 'residential', (True, True)),
    ({'oneway': 'reverse'}, 'residential', (True, True)),
    ({'oneway': 'reversible'}, 'residential', (False, False)),
    ({'oneway': 'alternating'}, 'residential', (False, False)),
    ({'junction': 'roundabout'}, 'tertiary', (True, False)),
    ({'junction': 'circular'}, 'tertiary', (True, False)),
    ({'junction': 'roundabout', 'oneway': 'no'}, 'tertiary', (False, False)),
    ({}, 'motorway', (True, False)),
    ({}, 'residential', (False, False)),
    ({'oneway': 'maybe'}, 'residential', (False, False)),
])
def test_get_one_way(tags, highway, expected):
    original = dict(tags)
    one_way, reversed_way, normalised = get_one_way(tags, highway)
    assert (one_way, reversed_way) == expected
    assert tags == original  # caller's dict untouched
    if expected == (True, False):
        assert normalised['oneway'] == 'yes'


def test_get_one_way_normalises_copy():
    _, _, normalised = get_one_way({'oneway': '0'}, 'residential')
    assert normalised == {'oneway': 'no'}


@pytest.mark.parametrize('tags, level, oneway, expected', [
    ({'lanes': '3'}, 3, False, 3.0),       # old code always returned 1 here
    ({'lanes': '2;3'}, 3, False, 2.0),
    ({'lanes': '1,5'}, 3, False, 1.5),
    ({'lanes': '0'}, 4, False, 2.0),
    ({'lanes': 'many'}, 4, True, 1.0),
    ({}, 3, False, 2.0), ({}, 6, True, 1.0), ({}, 7, True, 2.0), ({}, 8, False, 2.0), ({}, 2, False, 1.0),
])
def test_get_lanes(tags, level, oneway, expected):
    assert get_lanes(tags, level, oneway) == expected


@pytest.mark.parametrize('tags, highway, level, expected', [
    ({}, 'motorway', 8, (False, -1)),
    ({'foot': 'yes'}, 'motorway', 8, (True, 0)),
    ({'foot': 'no'}, 'residential', 3, (False, -1)),          # old code ignored explicit foot=no
    ({'foot': 'use_sidepath'}, 'primary', 6, (False, -1)),
    ({'access': 'private'}, 'residential', 3, (False, -1)),
    ({'access': 'private', 'foot': 'yes'}, 'residential', 3, (True, 1)),
    ({'access': 'yes'}, 'bridleway', 2, (True, 1)),
    ({'footway': 'sidewalk'}, 'footway', 2, (True, 3)),
    ({'pedestrian': 'yes'}, 'service', 2, (True, 1)),
    ({}, 'pedestrian', 2, (True, 2)),
    ({'segregated': 'yes'}, 'path', 2, (True, 3)),
    ({'foot': 'designated'}, 'path', 2, (True, 3)),
    ({}, 'cycleway', 2, (False, -1)),
    ({'foot': 'yes'}, 'cycleway', 2, (True, 1)),
    ({'foot': 'designated'}, 'cycleway', 2, (True, 3)),
    ({}, 'track', 2, (True, 2)),
    ({}, 'living_street', 3, (True, 2)),
    ({'sidewalk': 'both'}, 'primary', 6, (True, 1)),
    ({'sidewalk:left': 'yes'}, 'primary', 6, (True, 1)),
    ({'sidewalk': 'no'}, 'primary', 6, (True, 0)),
    ({'sidewalk': 'separate'}, 'primary', 6, (True, 0)),
    ({'sidewalk:left:surface': 'paved'}, 'primary', 6, (True, 0)),
    ({}, 'residential', 3, (True, 1)),
    ({}, 'tertiary', 4, (True, 0)),
])
def test_get_foot(tags, highway, level, expected):
    assert get_foot(tags, highway, level, 'fra') == expected


def test_get_foot_stairs_level_one():
    assert get_foot({'foot': 'yes'}, 'steps', 1, 'zzz') == (True, 2)


@pytest.mark.parametrize('value, expected', [
    ('50', 50), (30, 30), (30.4, 30), ('30 mph', 48), ('20mph', 32), ('10 knots', 19), ('50 km/h', 50),
    ('50;30', 50), ('walk', 6), ('FR:urban', 50), ('fr:rural', 80), ('DE:zone30', 30), ('zone30', 30),
    ('XX:urban', 50), ('FR:30', 30), ('FR:fast', -1), ('GB:nsl_single', 97), ('none', -1), ('signals', -1), ('variable', -1), ('', -1),
    (None, -1), (0, -1), ('0', -1), (True, -1),
])
def test_parse_max_speed(value, expected):
    assert parse_max_speed(value) == expected


def test_get_max_speed_fallback_keys():
    assert get_max_speed({}) == -1
    assert get_max_speed({'maxspeed': '70'}) == 70
    assert get_max_speed({'maxspeed': 'signals', 'zone:maxspeed': 'FR:30'}) == 30
    assert get_max_speed({'zone:maxspeed': 'DE:urban'}) == 50
    assert get_max_speed({'maxspeed:type': 'FR:motorway'}) == 130
    assert get_max_speed({'source:maxspeed': 'FR:zone30'}) == 30


def test_zone_table_values_are_positive():
    assert all(isinstance(v, int) and v > 0 for v in MAX_SPEED_ZONES.values())
    assert not math.isnan(sum(MAX_SPEED_ZONES.values()))
