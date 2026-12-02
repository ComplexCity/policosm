"""
GreenSpaces: an osmium handler extracting vegetation and parks.

Implements https://wiki.openstreetmap.org/wiki/Vegetation.  Each feature
gets a ``category``:

=================  ==========================================================
``tree_cover``     natural=wood, landuse=forest, natural=tree (point),
                   natural=tree_row (line)
``scrub``          natural=scrub, natural=heath, barrier=hedge (line)
``grass``          natural=grassland, natural=fell, landuse=grass, meadow,
                   greenfield, village_green, recreation_ground
``wetland``        natural=wetland, natural=marsh
``cultivated``     landuse=orchard, vineyard, allotments, plant_nursery
``park``           leisure=park, garden, common, nature_reserve, landuse=cemetery
=================  ==========================================================

When several keys match, ``leisure`` wins over ``landuse`` which wins over
``natural`` and ``barrier``.

Columns of :meth:`GreenSpaces.to_geodataframe`: ``osm_id``, ``osm_type``
(``node``/``way``/``relation``), ``category``, ``key``, ``value``, ``name``
and ``geometry`` (MultiPolygon, or Point/LineString for trees and hedges).
"""

from __future__ import annotations

import logging

import osmium
import shapely

from policosm.classes._areas import AreaHandler, area_geometry

logger = logging.getLogger(__name__)

__all__ = ['GreenSpaces', 'GREEN_TAGS', 'green_category']

#: ordered (key, {value: category}) lookup table
GREEN_TAGS: list[tuple[str, dict[str, str]]] = [
    ('leisure', {'park': 'park', 'garden': 'park', 'common': 'park', 'nature_reserve': 'park'}),
    ('landuse', {'forest': 'tree_cover', 'grass': 'grass', 'meadow': 'grass', 'greenfield': 'grass',
                 'village_green': 'grass', 'recreation_ground': 'grass', 'orchard': 'cultivated',
                 'vineyard': 'cultivated', 'allotments': 'cultivated', 'plant_nursery': 'cultivated',
                 'cemetery': 'park'}),
    ('natural', {'wood': 'tree_cover', 'tree': 'tree_cover', 'tree_row': 'tree_cover', 'scrub': 'scrub',
                 'heath': 'scrub', 'grassland': 'grass', 'fell': 'grass', 'wetland': 'wetland', 'marsh': 'wetland'}),
    ('barrier', {'hedge': 'scrub'}),
]

POINT_VALUES = frozenset({('natural', 'tree')})
LINE_VALUES = frozenset({('natural', 'tree_row'), ('barrier', 'hedge')})


def green_category(tags) -> tuple[str, str, str] | None:
    """Return ``(category, key, value)`` for the first matching vegetation tag, None otherwise."""
    for key, values in GREEN_TAGS:
        value = tags.get(key)
        if value in values:
            return values[value], key, value
    return None


class GreenSpaces(AreaHandler):
    """
    Osmium handler collecting green spaces.

    Parameters
    ----------
    points_and_lines : bool
        Also collect isolated trees (points), tree rows and hedges (lines).

    Examples
    --------
    >>> green = GreenSpaces()
    >>> green.apply_file('city.osm.pbf')
    >>> parks = green.to_geodataframe().query("category == 'park'")
    """

    columns = ['osm_id', 'osm_type', 'category', 'key', 'value', 'name']

    def __init__(self, points_and_lines: bool = True):
        super().__init__()
        self.points_and_lines = points_and_lines

    def area(self, a) -> None:
        match = green_category(a.tags)
        if match is None or (match[1], match[2]) in LINE_VALUES | POINT_VALUES:
            return
        geometry = area_geometry(a)
        if geometry is not None:
            self.records.append((a.orig_id(), 'way' if a.from_way() else 'relation', *match,
                                 a.tags.get('name'), geometry))

    def node(self, n) -> None:
        if not self.points_and_lines:
            return
        match = green_category(n.tags)
        if match is None or (match[1], match[2]) not in POINT_VALUES or not n.location.valid():
            return
        self.records.append((n.id, 'node', *match, n.tags.get('name'),
                             shapely.Point(n.location.lon, n.location.lat)))

    def way(self, w) -> None:
        if not self.points_and_lines:
            return
        match = green_category(w.tags)
        if match is None or (match[1], match[2]) not in LINE_VALUES:
            return
        try:
            coords = [(n.location.lon, n.location.lat) for n in w.nodes if n.location.valid()]
        except osmium.InvalidLocationError:
            return
        if len(coords) >= 2:
            self.records.append((w.id, 'way', *match, w.tags.get('name'), shapely.LineString(coords)))
