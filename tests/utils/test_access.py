import pytest

from policosm.utils.access import access_dict, get_access


@pytest.mark.parametrize('country, highway, kind, expected', [
    ('fra', 'tertiary', 'bicycle', True),
    ('fra', 'motorway', 'bicycle', False),
    ('fra', 'demolished', 'foot', False),
    ('fra', 'stairs', 'foot', True),
    ('zzz', 'cycleway', 'bicycle', True),
    ('zzz', 'space_way', 'bicycle', True),     # unknown highway -> level 3 default table
    ('zzz', 'motorway', 'foot', False),
    ('zzz', 'footway', 'motorcar', False),
    ('zzz', 'residential', 'motorcar', True),
    ('zzz', 'residential', 'unicorn', False),  # unknown access type cannot be decided
])
def test_get_access(country, highway, kind, expected):
    assert get_access(country, highway, kind) is expected


def test_country_tables_have_default_shape():
    assert 'default' in access_dict
    for table in access_dict.values():
        assert set(table) == {'highway', 'level'}


@pytest.mark.parametrize('country', ['fra', 'zzz', 'deu', 'usa'])
def test_steps_and_corridors_are_pedestrian_only(country):
    for highway in ('steps', 'corridor', 'platform'):
        assert get_access(country, highway, 'foot') is True
        for vehicle in ('motorcar', 'bicycle', 'motorcycle', 'hgv'):
            assert get_access(country, highway, vehicle) is False


@pytest.mark.parametrize('country', ['fra', 'zzz'])
def test_service_roads_allow_cars(country):
    assert get_access(country, 'service', 'motorcar') is True


def test_highway_rule_beats_country_level_rule():
    # France has no 'steps' rule and its level-2 rule allows every vehicle
    assert access_dict['fra']['level'][2]['motorcar'] == 'yes'
    assert 'steps' not in access_dict['fra']['highway']
    assert get_access('fra', 'steps', 'motorcar') is False
    # a highway rule of the country still wins over the default one
    assert get_access('fra', 'cycleway', 'foot') is (access_dict['fra']['highway']['cycleway']['foot'] != 'no')
