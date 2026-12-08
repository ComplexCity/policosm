import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from policosm.extractors import merge_facilities, read_sirene
from policosm.extractors.sirene import NAF_CATEGORIES, naf_category, territory_epsg

ROWS = [
    # siret, state, diffusion, nomenclature, naf, x, y, commune, sign, usual name
    ("1", "A", "O", "NAFRev2", "47.24Z", "842000.0", "6519000.0", "69381", "BOULANGERIE", None),
    ("2", "A", "O", "NAFRev2", "86.21Z", "842100.0", "6519000.0", "69382", None, "CABINET"),
    ("3", "F", "O", "NAFRev2", "56.10A", "842200.0", "6519000.0", "69381", "FERME", None),  # closed
    ("4", "A", "P", "NAFRev2", "86.90D", "[ND]", "[ND]", "69381", "[ND]", "[ND]"),  # not diffused
    ("5", "A", "O", "NAFRev2", "62.01Z", "842300.0", "6519000.0", "69381", "SOFT", None),  # unclassified
    ("6", "A", "O", "NAF1993", "52.4C", "842400.0", "6519000.0", "69381", "OLD", None),  # old nomenclature
    ("7", "A", "O", "NAFRev2", "47.73Z", "340000.0", "7660000.0", "97411", "PHARMACIE", None),  # La Réunion
    ("8", "A", "O", "NAFRev2", "56.30Z", "652000.0", "6862000.0", "75056", "CAFE", None),
]
COLUMNS = ["siret", "etatAdministratifEtablissement", "statutDiffusionEtablissement",
           "nomenclatureActivitePrincipaleEtablissement", "activitePrincipaleEtablissement",
           "coordonneeLambertAbscisseEtablissement", "coordonneeLambertOrdonneeEtablissement",
           "codeCommuneEtablissement", "enseigne1Etablissement", "denominationUsuelleEtablissement"]


@pytest.fixture(params=["parquet", "csv"])
def stock(tmp_path, request):
    frame = pd.DataFrame(ROWS, columns=COLUMNS)
    frame["extra"] = "ignored"
    path = tmp_path / f"stock.{request.param}"
    if request.param == "parquet":
        frame.to_parquet(path)
    else:
        frame.to_csv(path, index=False)
    return path


def test_naf_category():
    assert naf_category(["47.24Z", "86.22B", "62.01Z", None, "56.10C"]).tolist() == [
        "food", "health", None, None, "eating"]
    # longest prefix wins
    custom = {"a": ["86"], "b": ["86.21"]}
    assert naf_category(["86.21Z", "86.10Z"], custom).tolist() == ["b", "a"]
    assert set(NAF_CATEGORIES) <= {"food", "education", "health", "sport", "culture", "parks", "eating",
                                   "services", "transit"}


def test_territory_epsg():
    assert territory_epsg(["69123", "2A004", "97411", "97101", "97302", "97608", None]).tolist() == [
        2154, 2154, 2975, 5490, 2972, 4471, 2154]


def test_read_department(stock):
    lyon = read_sirene(stock, departments=["69"], batch_size=3)
    assert lyon.crs == "EPSG:2154"
    assert lyon["siret"].tolist() == ["1", "2"]
    assert lyon["category"].tolist() == ["food", "health"]
    assert lyon["name"].tolist() == ["BOULANGERIE", "CABINET"]
    assert lyon.geometry.iloc[0].equals(Point(842000, 6519000))


def test_read_options(stock):
    every = read_sirene(stock, active=False, keep_unclassified=True)
    assert every.crs == "EPSG:4326"  # metropole and La Réunion together
    assert set(every["siret"]) == {"1", "2", "3", "5", "7", "8"}
    assert every.loc[every["siret"] == "5", "category"].isna().all()
    reunion = every[every["siret"] == "7"].geometry.iloc[0]
    assert -21.5 < reunion.y < -20.8 and 55 < reunion.x < 56  # UTM 40S reprojected
    paris = read_sirene(stock, communes=["75056"], crs="EPSG:3857")
    assert paris["category"].tolist() == ["eating"] and paris.crs == "EPSG:3857"
    assert read_sirene(stock, communes=["01001"]).empty


def test_merge_facilities():
    osm = gpd.GeoDataFrame({"category": ["food", "food", "health"], "name": ["a", "b", "c"]},
                           geometry=[Point(0, 0), Point(1000, 0), Point(0, 0)], crs="EPSG:2154")
    sirene = gpd.GeoDataFrame({"category": ["food", "food", "health", "eating"], "siret": ["1", "2", "3", "4"]},
                              geometry=[Point(10, 0), Point(20, 0), Point(500, 0), Point(0, 0)], crs="EPSG:2154")
    merged = merge_facilities(osm, sirene, distance=50, names=["osm", "sirene"])
    # 1 duplicates osm "a" (nearest); 2 is near "a" too but "a" is taken; 3 is too far; 4 another category
    assert merged["source"].tolist() == ["osm"] * 3 + ["sirene"] * 3
    assert merged.loc[merged["source"] == "sirene", "siret"].tolist() == ["2", "3", "4"]
    assert merged["matched"].tolist() == [True, False, False, False, False, False]
    assert merged.loc[0, "name"] == "a" and pd.isna(merged.loc[3, "name"])
    with pytest.raises(ValueError):
        merge_facilities()
    with pytest.raises(ValueError):
        merge_facilities(osm.to_crs(4326), sirene)
    with pytest.raises(ValueError):
        merge_facilities(osm, sirene.drop(columns="category"))
    with pytest.raises(ValueError):
        merge_facilities(osm, sirene, names=["one"])


def test_other_nomenclature_warns(tmp_path, caplog):
    frame = pd.DataFrame(ROWS, columns=COLUMNS)
    frame.loc[frame["nomenclatureActivitePrincipaleEtablissement"] == "NAFRev2",
              "nomenclatureActivitePrincipaleEtablissement"] = "NAFRev2025"
    frame.loc[0, "activitePrincipaleEtablissement"] = "56.11J"
    path = tmp_path / "naf25.parquet"
    frame.to_parquet(path)
    with caplog.at_level("WARNING", logger="policosm.extractors.sirene"):
        assert read_sirene(path).empty
    assert "NAF 2025" in caplog.text and "NAFRev2025" in caplog.text
    naf25 = read_sirene(path, nomenclature="NAFRev2025", categories={"eating": ["56.11"]})
    assert naf25["siret"].tolist() == ["1"]
