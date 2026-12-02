import pytest

from policosm.utils.projections import countries_epsg, get_most_accurate_epsg, get_utm_epsg


@pytest.mark.parametrize('coordinates, expected', [
    ((72.88261, 19.07283), 32643),     # Mumbai: no national area -> UTM 43N
    ((-115.13722, 36.17497), 3607),    # Las Vegas: Nevada state plane
    ((2.320582, 48.859489), 3949),     # Paris: CC49
    ((-170.5, -60.0), 32702),          # southern ocean -> UTM 2S
])
def test_most_accurate_epsg(coordinates, expected):
    assert get_most_accurate_epsg(coordinates) == expected


@pytest.mark.parametrize('coordinates, expected', [
    ((-170.0, 10.0), 32602),   # zone 2 is zero padded (old code returned 3262)
    ((-170.0, -14.0), 32702),
    ((2.35, 48.85), 32631),
    ((174.8, -41.3), 32760),
    ((0.0, 0.0), 32631),
    ((10.0, 60.0), 32632),     # special Norway zone handled by utm
])
def test_utm_epsg(coordinates, expected):
    assert get_utm_epsg(coordinates) == expected


@pytest.mark.parametrize('bad', [(200.0, 0.0), (0.0, 95.0), ('a', 1), (1,)])
def test_invalid_coordinates(bad):
    with pytest.raises((ValueError, TypeError)):
        get_most_accurate_epsg(bad)


def test_table_is_cached():
    assert countries_epsg() is countries_epsg()
    table = countries_epsg()
    assert {'name', 'epsg', 'area', 'geometry'} <= set(table.columns)
    assert table.crs.to_epsg() == 4326
