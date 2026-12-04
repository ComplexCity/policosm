"""
GreenSpaces: an osmium handler extracting everything alive mapped in OSM: trees, shrubs, flowers, grass, forests,
wetlands, crops, parks and gardens, as points, lines and polygons.

Implements https://wiki.openstreetmap.org/wiki/Vegetation and https://wiki.openstreetmap.org/wiki/Key:landcover.
Each feature gets a ``category``:

=================  =====================================================================================
``tree_cover``     natural=wood, landuse=forest, landcover=trees, natural=tree (point),
                   natural=tree_row (line), streets with tree_lined=* (line)
``scrub``          natural=scrub, natural=shrubbery, natural=heath, natural=shrub (point),
                   landcover=scrub, barrier=hedge (line, polygon with area=yes)
``flowers``        landuse=flowerbed, landcover=flowerbed
``grass``          natural=grassland, natural=fell, natural=tundra, landuse=grass, meadow, greenfield,
                   village_green, recreation_ground, landcover=grass, leisure=golf_course
``wetland``        natural=wetland, natural=marsh, natural=reedbed, landcover=reeds
``cultivated``     landuse=orchard, vineyard, allotments, plant_nursery, farmland, greenhouse_horticulture
``park``           leisure=park, garden, common, nature_reserve, landuse=cemetery
``plant``          natural=plant (point), landcover=greenery and other vegetation
=================  =====================================================================================

When several keys match, ``leisure`` wins over ``landuse``, then ``landcover``, ``natural`` and ``barrier``.
Features are not exclusive: a park often contains separately mapped trees, lawns and flowerbeds, so do not add the
areas of overlapping features (dissolve them first).

Columns of :meth:`GreenSpaces.to_geodataframe`:

* ``osm_id``, ``osm_type`` (``node``/``way``/``relation``), ``category``, ``key``, ``value``, ``name``;
* what is known about the plants: ``genus``, ``species``, ``leaf_type`` (broadleaved, needleleaved, mixed),
  ``leaf_cycle`` (deciduous, evergreen, mixed), ``height`` (m), ``circumference`` (trunk, m), ``diameter_crown``
  (m), ``denotation`` (urban, avenue_tree, natural_monument...);
* ``access`` (yes, private, customers...: public parks versus private gardens);
* ``geometry``: MultiPolygon for areas, LineString for tree rows, hedges and tree-lined streets, Point for single
  trees and plants (and for any green tag mapped on a node).
"""

from __future__ import annotations

import logging

import osmium
import shapely

from policosm.classes._areas import AreaHandler, area_geometry, first_number

logger = logging.getLogger(__name__)

__all__ = ['GreenSpaces', 'GREEN_TAGS', 'GREEN_CATEGORIES', 'green_category']

#: ordered (key, {value: category}) lookup table
GREEN_TAGS: list[tuple[str, dict[str, str]]] = [
    ('leisure', {'park': 'park', 'garden': 'park', 'common': 'park', 'nature_reserve': 'park',
                 'golf_course': 'grass'}),
    ('landuse', {'forest': 'tree_cover', 'grass': 'grass', 'meadow': 'grass', 'greenfield': 'grass',
                 'village_green': 'grass', 'recreation_ground': 'grass', 'flowerbed': 'flowers',
                 'orchard': 'cultivated', 'vineyard': 'cultivated', 'allotments': 'cultivated',
                 'plant_nursery': 'cultivated', 'farmland': 'cultivated', 'greenhouse_horticulture': 'cultivated',
                 'cemetery': 'park'}),
    ('landcover', {'trees': 'tree_cover', 'wood': 'tree_cover', 'scrub': 'scrub', 'grass': 'grass',
                   'flowerbed': 'flowers', 'reeds': 'wetland', 'greenery': 'plant', 'vegetation': 'plant'}),
    ('natural', {'wood': 'tree_cover', 'tree': 'tree_cover', 'tree_row': 'tree_cover', 'tree_group': 'tree_cover',
                 'scrub': 'scrub', 'shrubbery': 'scrub', 'shrub': 'scrub', 'heath': 'scrub', 'moor': 'scrub',
                 'grassland': 'grass', 'fell': 'grass', 'tundra': 'grass', 'wetland': 'wetland', 'marsh': 'wetland',
                 'reedbed': 'wetland', 'plant': 'plant'}),
    ('barrier', {'hedge': 'scrub'}),
]

#: every category, in the order of the module table
GREEN_CATEGORIES = ('tree_cover', 'scrub', 'flowers', 'grass', 'wetland', 'cultivated', 'park', 'plant')

#: values mapped as lines (an area only with area=yes)
LINE_VALUES = frozenset({('natural', 'tree_row'), ('barrier', 'hedge')})
#: values that are single plants (points)
POINT_VALUES = frozenset({('natural', 'tree'), ('natural', 'shrub'), ('natural', 'plant')})

ATTRIBUTES = ['genus', 'species', 'leaf_type', 'leaf_cycle', 'height', 'circumference', 'diameter_crown',
              'denotation', 'access']
NUMERIC = frozenset({'height', 'circumference', 'diameter_crown'})


def green_category(tags) -> tuple[str, str, str] | None:
    """Return ``(category, key, value)`` for the first matching vegetation tag, None otherwise."""
    for key, values in GREEN_TAGS:
        value = tags.get(key)
        if value in values:
            return values[value], key, value
    return None


def _attributes(tags) -> tuple:
    values = []
    for key in ATTRIBUTES:
        value = tags.get(key)
        if key == 'species' and value is None:
            value = tags.get('taxon')
        values.append(first_number(value) if key in NUMERIC else value)
    return tuple(values)


class GreenSpaces(AreaHandler):
    """
    Osmium handler collecting everything alive: green areas, tree rows, hedges, tree-lined streets, single trees.

    Parameters
    ----------
    points_and_lines : bool
        Also collect points (single trees, shrubs, plants, green tags on nodes) and lines (tree rows, hedges,
        tree-lined streets).

    Examples
    --------
    >>> green = GreenSpaces()
    >>> green.apply_file('city.osm.pbf')
    >>> trees = green.to_geodataframe().query("category == 'tree_cover' and osm_type == 'node'")
    """

    columns = ['osm_id', 'osm_type', 'category', 'key', 'value', 'name'] + ATTRIBUTES

    def __init__(self, points_and_lines: bool = True):
        super().__init__()
        self.points_and_lines = points_and_lines

    def area(self, a) -> None:
        match = green_category(a.tags)
        if match is None or (match[1], match[2]) in POINT_VALUES:
            return
        if (match[1], match[2]) in LINE_VALUES and a.tags.get('area') != 'yes':
            return
        geometry = area_geometry(a)
        if geometry is not None:
            self.records.append((a.orig_id(), 'way' if a.from_way() else 'relation', *match,
                                 a.tags.get('name'), *_attributes(a.tags), geometry))

    def node(self, n) -> None:
        if not self.points_and_lines or not n.tags:
            return
        match = green_category(n.tags)
        if match is None or not n.location.valid():
            return
        self.records.append((n.id, 'node', *match, n.tags.get('name'), *_attributes(n.tags),
                             shapely.Point(n.location.lon, n.location.lat)))

    def way(self, w) -> None:
        if not self.points_and_lines:
            return
        match = green_category(w.tags)
        if match is not None and ((match[1], match[2]) not in LINE_VALUES
                                  or (w.tags.get('area') == 'yes' and w.is_closed())):
            return  # areas are handled by area(); unclosed area tags are broken data
        if match is None:
            lined = w.tags.get('tree_lined')
            if lined is None or lined == 'no' or 'highway' not in w.tags:
                return
            match = ('tree_cover', 'tree_lined', lined)
        try:
            coords = [(n.location.lon, n.location.lat) for n in w.nodes if n.location.valid()]
        except osmium.InvalidLocationError:
            return
        if len(coords) >= 2:
            self.records.append((w.id, 'way', *match, w.tags.get('name'), *_attributes(w.tags),
                                 shapely.LineString(coords)))
