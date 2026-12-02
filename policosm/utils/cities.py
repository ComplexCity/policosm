"""
Small catalogue of reference cities (INSEE codes) used by examples.

Created in June 2016 in ComplexCity Lab, @author: github.com/fpfaende
"""

cities = {'France': [
    ('Megève', '74173'),
    ('Miribel', '01249'),
    ('Marseille', '13055'),
    ('Grenoble', '38185')]
}


def get_cities() -> dict[str, list[tuple[str, str]]]:
    """Return the catalogue as ``{country: [(name, code), ...]}`` (a copy)."""
    return {country: list(entries) for country, entries in cities.items()}


def get_cities_PBF(city: str) -> str | None:
    """Return the ``<code>.pbf`` file name for *city* (case insensitive), None if unknown."""
    for entries in cities.values():
        for name, code in entries:
            if name.lower() == city.lower():
                return code + '.pbf'
    return None
