import logging

import pytest

from policosm.utils import levels as levels_module
from policosm.utils.levels import France, get_level, levels


@pytest.mark.parametrize('level, highways', [
    (0, ['construction', 'demolished', 'raceway', 'abandoned', 'disused', 'foo', 'no', 'projected', 'planned',
         'proposed', 'razed', 'dismantled', 'historic']),
    (1, ['steps', 'stairway', 'stairs', 'elevator', 'corridor', 'hallway', 'slide']),
    (2, ['services', 'busway', 'bus_guideway', 'access', 'bus_stop', 'via_ferrata', 'access_ramp',
         'emergency_access_point', 'emergency_bay', 'service', 'footway', 'traffic_island', 'virtual', 'cyleway',
         'cycleway', 'byway', 'path', 'track', 'pedestrian', 'platform', 'bridleway', 'rest_area', 'escape']),
    (3, ['residential', 'yes', 'unclassified', 'crossing', 'unknown', 'bridge', 'lane', 'ford', 'psv',
         'living_street', 'alley']),
    (4, ['tertiary', 'tertiary_link', 'turning_circle', 'road', 'roundabout', 'ice_road']),
    (5, ['secondary', 'secondary_link']),
    (6, ['primary', 'primary_link']),
    (7, ['trunk', 'trunk_link']),
    (8, ['motorway', 'motorway_link', 'ramp']),
])
def test_known(level, highways):
    for highway in highways:
        assert get_level(highway) == level


def test_unknown_defaults_to_3_and_warns_once(caplog):
    levels_module._unknown_highways.discard('zzz-unknown')
    with caplog.at_level(logging.WARNING, logger='policosm.utils.levels'):
        assert get_level('zzz-unknown') == 3
        assert get_level('zzz-unknown') == 3
    assert sum('zzz-unknown' in r.message for r in caplog.records) == 1


def test_tables_consistent():
    assert set(levels.values()) == set(range(9))
    assert sorted(France['speeds']) == list(range(9))


def test_import_does_not_change_root_logger_level():
    assert logging.getLogger().level == logging.WARNING
