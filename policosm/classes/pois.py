"""
Points of interest: shops, services and amenities grouped into the categories of a 15-minute city.

:data:`CATEGORIES` maps OSM tags to nine service categories, close to the everyday functions of the 15-minute
city literature (food shopping, education, health, sport, culture and leisure, parks, eating out, services, public
transport). It is a policosm default, not a published standard: pass your own mapping to :class:`Pois`.

Columns of :meth:`Pois.to_geodataframe`: ``osm_id``, ``osm_type`` (``node``/``way``/``relation``), ``category``,
``tag`` (e.g. ``shop=bakery``), ``name`` and a Point ``geometry`` (a point inside the area for ways and relations).
"""

from __future__ import annotations

import shapely

from policosm.classes._areas import AreaHandler, area_geometry

__all__ = ["CATEGORIES", "Pois", "poi_category"]

#: {category: {OSM key: set of values, or "*" for any value}}
CATEGORIES = {
    "food": {"shop": {"supermarket", "convenience", "bakery", "butcher", "greengrocer", "grocery", "deli",
                      "cheese", "seafood", "frozen_food", "organic", "health_food", "farm"},
             "amenity": {"marketplace"}},
    "education": {"amenity": {"school", "kindergarten", "childcare", "college", "university", "library"}},
    "health": {"amenity": {"doctors", "clinic", "hospital", "pharmacy", "dentist"},
               "healthcare": "*"},
    "sport": {"leisure": {"sports_centre", "fitness_centre", "swimming_pool", "pitch", "sports_hall", "stadium",
                          "track"}},
    "culture": {"amenity": {"cinema", "theatre", "arts_centre", "community_centre", "social_centre",
                            "place_of_worship", "music_venue"},
                "tourism": {"museum", "gallery"}},
    "parks": {"leisure": {"park", "playground", "garden", "nature_reserve", "dog_park"}},
    "eating": {"amenity": {"restaurant", "cafe", "bar", "pub", "fast_food", "food_court", "ice_cream", "biergarten"}},
    "services": {"amenity": {"post_office", "bank", "townhall", "police", "fire_station", "post_box", "atm",
                             "recycling", "social_facility"},
                 "shop": {"hairdresser", "laundry", "dry_cleaning", "optician", "chemist", "hardware", "doityourself",
                          "bicycle", "books", "newsagent", "clothes", "shoes"}},
    "transit": {"public_transport": {"platform", "stop_position", "station"},
                "highway": {"bus_stop"}, "railway": {"station", "halt", "tram_stop", "subway_entrance"}},
}


def poi_category(tags, categories=CATEGORIES) -> tuple[str, str] | None:
    """``(category, "key=value")`` of the first matching tag, or None."""
    for category, keys in categories.items():
        for key, values in keys.items():
            value = tags.get(key)
            if value is not None and value != "no" and (values == "*" or value in values):
                return category, f"{key}={value}"
    return None


class Pois(AreaHandler):
    """
    Osmium handler collecting points of interest (nodes, closed ways and multipolygons).

    Parameters
    ----------
    categories : mapping, optional
        ``{category: {key: values or "*"}}``; default :data:`CATEGORIES`.

    Examples
    --------
    >>> pois = Pois()
    >>> pois.apply_file("city.osm.pbf")
    >>> gdf = pois.to_geodataframe(project_to_meters=True)
    """

    columns = ["osm_id", "osm_type", "category", "tag", "name"]

    def __init__(self, categories=None):
        super().__init__()
        self.categories = CATEGORIES if categories is None else categories

    def node(self, n) -> None:
        if not n.tags or not n.location.valid():
            return
        match = poi_category(n.tags, self.categories)
        if match is not None:
            self.records.append((n.id, "node", match[0], match[1], n.tags.get("name"),
                                 shapely.Point(n.location.lon, n.location.lat)))

    def area(self, a) -> None:
        match = poi_category(a.tags, self.categories)
        if match is None:
            return
        geometry = area_geometry(a)
        if geometry is None:
            return
        self.records.append((a.orig_id(), "way" if a.from_way() else "relation", match[0], match[1],
                             a.tags.get("name"), geometry.representative_point()))
