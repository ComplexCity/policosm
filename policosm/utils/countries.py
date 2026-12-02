"""
Country level traffic rules.

``right_hand_drive_countries`` lists the ISO 3166-1 alpha-3 codes of countries
where vehicles keep left (the steering wheel is on the right).

Created in June 2016 in ComplexCity Lab, @author: github.com/fpfaende
"""

right_hand_drive_countries = frozenset({
    'aia', 'atg', 'aus', 'bhs', 'bgd', 'brb', 'bmu', 'btn', 'bwa', 'brn', 'cym', 'cxr', 'cck', 'cok', 'cyp', 'dma',
    'tls', 'gbr', 'flk', 'fji', 'glp', 'ggy', 'guy', 'hkg', 'ind', 'idn', 'irl', 'imn', 'jam', 'jpn', 'jey', 'ken',
    'kir', 'lso', 'mwi', 'mys', 'mdv', 'mlt', 'mus', 'msr', 'moz', 'nam', 'nru', 'npl', 'nzl', 'niu', 'nfk', 'pak',
    'png', 'pcn', 'kna', 'lca', 'shn', 'wsm', 'syc', 'sgp', 'slb', 'zaf', 'lka', 'sur', 'tza', 'tha', 'tkl', 'ton',
    'tto', 'tca', 'tuv', 'uga', 'vgb', 'vir', 'zmb', 'zwe',
})


def is_right_hand_drive(country_iso3: str) -> bool:
    """Return True when traffic keeps left in *country_iso3* (case insensitive)."""
    return isinstance(country_iso3, str) and country_iso3.lower() in right_hand_drive_countries
