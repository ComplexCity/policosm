import importlib.util
from pathlib import Path

import pytest

from policosm.classes.pois import CATEGORIES, Pois, poi_category

_spec = importlib.util.spec_from_file_location('pois_osm_fixture', Path(__file__).with_name('_osm_fixture.py'))
_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture)
write_osm = _fixture.write_osm

NODES = {
    1: (2.350, 48.850, {"shop": "bakery", "name": "Chez Paul"}),
    2: (2.351, 48.850, {"amenity": "pharmacy"}),
    3: (2.352, 48.850, {"healthcare": "physiotherapist"}),
    4: (2.353, 48.850, {"amenity": "bench"}),           # not a facility
    5: (2.354, 48.850, {"shop": "no"}),
    6: (2.355, 48.850),
    11: (2.360, 48.850), 12: (2.361, 48.850), 13: (2.361, 48.851), 14: (2.360, 48.851),
}


def test_poi_category():
    assert poi_category({"shop": "supermarket"}) == ("food", "shop=supermarket")
    assert poi_category({"healthcare": "anything"}) == ("health", "healthcare=anything")
    assert poi_category({"highway": "bus_stop"}) == ("transit", "highway=bus_stop")
    assert poi_category({"amenity": "bench"}) is None and poi_category({}) is None
    assert poi_category({"shop": "bakery"}, {"bread": {"shop": {"bakery"}}}) == ("bread", "shop=bakery")
    assert set(CATEGORIES) == {"food", "education", "health", "sport", "culture", "parks", "eating", "services",
                               "transit"}


def test_pois_nodes_and_areas(write_osm):
    ways = [(100, [11, 12, 13, 14, 11], {"leisure": "park", "name": "Square"}),
            (101, [11, 12, 13, 14, 11], {"building": "yes"})]
    handler = Pois()
    handler.apply_file(write_osm(nodes=NODES, ways=ways))
    gdf = handler.to_geodataframe()
    assert list(gdf.columns) == ["osm_id", "osm_type", "category", "tag", "name", "geometry"]
    assert sorted(gdf["category"]) == ["food", "health", "health", "parks"]
    park = gdf[gdf["category"] == "parks"].iloc[0]
    assert park.osm_type == "way" and park["name"] == "Square" and park.geometry.geom_type == "Point"
    assert park.geometry.within(__import__("shapely").box(2.360, 48.850, 2.361, 48.851))
    bakery = gdf[gdf["tag"] == "shop=bakery"].iloc[0]
    assert bakery.osm_type == "node" and bakery["name"] == "Chez Paul" and bakery.osm_id == 1


def test_custom_categories_and_extractor(write_osm):
    import policosm as pco

    path = write_osm(nodes=NODES)
    only = Pois({"pharmacies": {"amenity": {"pharmacy"}}})
    only.apply_file(path)
    assert only.to_geodataframe()["category"].tolist() == ["pharmacies"]
    gdf = pco.extractors.facilities(path, project_to_meters=True)
    assert len(gdf) == 3 and gdf.crs.is_projected
