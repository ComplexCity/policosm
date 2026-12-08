from policosm.utils.cities import get_cities, get_cities_PBF


def test_get_cities_returns_copy():
    cities = get_cities()
    assert ('Miribel', '01249') in cities['France']
    cities['France'].clear()
    assert get_cities()['France']


def test_get_cities_pbf():
    assert get_cities_PBF('miribel') == '01249.pbf'
    assert get_cities_PBF('Atlantis') is None
