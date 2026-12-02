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
