"""
French establishments from the SIRENE register (INSEE), as facilities in the 15-minute categories.

SIRENE lists every establishment of every company in France with its activity code (NAF rev. 2) and, in the
``StockEtablissement`` file, Lambert coordinates. It complements OpenStreetMap: complete for shops, doctors, banks,
restaurants (as far as the activity code tells), but it has no parks, no public transport stops, and the activity of
an establishment is its *declared* main activity (a head office registered as a bank is counted as a bank branch).

Data: "Sirene : Fichier StockEtablissement (parquet)", monthly, Licence Ouverte 2.0,
https://www.data.gouv.fr/datasets/base-sirene-des-entreprises-et-de-leurs-etablissements-siren-siret
(stable URL ``https://www.data.gouv.fr/api/1/datasets/r/a29c1297-1f92-4e2a-8f6b-8c902ce96c5f``, about 2.2 GB).
The CSV version (zip) is read too.

Notes on the file:

* ``etatAdministratifEtablissement``: ``A`` active, ``F`` closed (kept only with ``active=False``).
* Establishments of individuals who refused diffusion (``statutDiffusionEtablissement = P``) have ``[ND]`` instead of
  coordinates and names: they cannot be placed and are dropped (a few percent, more among sole traders such as
  doctors and nurses).
* Coordinates are in the projection of each territory, not given in the file: Lambert-93 (EPSG:2154) for
  metropolitan France and Corsica, UTM 20N (5490) for Guadeloupe and Martinique (and Saint-Barthélemy,
  Saint-Martin), UTM 22N (2972) for Guyane, UTM 40S (2975) for La Réunion, UTM 38S (4471) for Mayotte; see
  :data:`TERRITORY_EPSG`.
* Only rows whose ``nomenclatureActivitePrincipaleEtablissement`` is *nomenclature* (default ``NAFRev2``) are
  classified; older rows use NAF 1993, NAFRev1 or NAP codes and are mostly closed establishments.
* NAF 2025: from January 2027 INSEE codes the activity in NAF 2025 (e.g. 56.10C becomes 56.11J). Files from then on
  need ``nomenclature=`` the new value (check ``nomenclatureActivitePrincipaleEtablissement``) and *categories* in
  NAF 2025 codes, built from INSEE's NAF rev. 2 -> NAF 2025 correspondence table; :func:`read_sirene` warns when
  a file has no row in the requested nomenclature.
* Left out on purpose: market stalls (47.81, mostly itinerant traders registered at home), associations (94.99),
  public administration (84.11, offices rather than town halls); 64.19 (banks) includes head offices.

:data:`NAF_CATEGORIES` is a policosm default mapping onto the categories of :mod:`policosm.classes.pois`; pass your
own ``{category: [NAF code or prefix, ...]}``.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Iterable, Iterator, Mapping

import geopandas as gpd
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

__all__ = ["NAF_CATEGORIES", "TERRITORY_EPSG", "SIRENE_URL", "naf_category", "read_sirene", "territory_epsg"]

SIRENE_URL = "https://www.data.gouv.fr/api/1/datasets/r/a29c1297-1f92-4e2a-8f6b-8c902ce96c5f"

#: Commune code prefix -> EPSG of the Lambert/UTM coordinates (every other commune: 2154).
TERRITORY_EPSG = {"971": 5490, "972": 5490, "977": 5490, "978": 5490, "973": 2972, "974": 2975, "976": 4471}

#: {category: NAF rev. 2 codes or prefixes ("86.22" matches 86.22A, 86.22B, 86.22C)}.
NAF_CATEGORIES = {
    "food": ["47.11B", "47.11C", "47.11D", "47.11E", "47.11F",  # general food stores to hypermarkets
             "47.11A",  # frozen food
             "47.21", "47.22", "47.23", "47.24", "47.25", "47.29",  # specialised food shops
             "10.71B", "10.71C", "10.71D", "10.13B"],  # bakeries, pastry, delicatessen (craft shops)
    "education": ["85.10", "85.20", "85.31", "85.32", "85.41", "85.42",  # pre-primary to higher education
                  "88.91A",  # childcare (crèches)
                  "91.01"],  # libraries (as OSM amenity=library)
    "health": ["86.10",  # hospitals
               "86.21", "86.22", "86.23",  # general practitioners, specialists, dentists
               "86.90B", "86.90D", "86.90E", "86.90F",  # laboratories, nurses and midwives, physiotherapy, other
               "47.73"],  # pharmacies
    "sport": ["93.11", "93.12", "93.13"],  # sports facilities, clubs, fitness centres
    "culture": ["59.14",  # cinemas
                "90.01", "90.04",  # performing arts, theatres and concert halls
                "91.02", "91.03",  # museums, historical sites
                "94.91"],  # religious organisations (places of worship)
    "parks": ["91.04"],  # botanical and zoological gardens (parks themselves are not in SIRENE)
    "eating": ["56.10A", "56.10B", "56.10C", "56.30"],  # restaurants, cafeterias, fast food, bars and cafés
    "services": ["53.10",  # post offices
                 "64.19",  # banks
                 "96.02", "96.01B",  # hairdressers and beauty, dry cleaning
                 "47.26", "47.61", "47.62", "47.71", "47.72", "47.52", "47.64", "47.75", "47.78A",
                 # tobacco, books, newspapers, clothes, shoes, hardware, sport goods, perfume, opticians
                 ],
}

COLUMNS = ["siret", "etatAdministratifEtablissement", "statutDiffusionEtablissement",
           "nomenclatureActivitePrincipaleEtablissement", "activitePrincipaleEtablissement",
           "coordonneeLambertAbscisseEtablissement", "coordonneeLambertOrdonneeEtablissement",
           "codeCommuneEtablissement", "enseigne1Etablissement", "denominationUsuelleEtablissement"]


def naf_category(codes, categories: Mapping[str, Iterable[str]] | None = None) -> pd.Series:
    """
    Category of every NAF code (None when not in *categories*); the longest matching code or prefix wins.

    >>> naf_category(["47.24Z", "86.21Z", "62.01Z"]).tolist()
    ['food', 'health', None]
    """
    categories = NAF_CATEGORIES if categories is None else categories
    codes = pd.Series(codes, dtype=object)
    result = pd.Series(None, index=codes.index, dtype=object)
    prefixes = sorted(((p, c) for c, ps in categories.items() for p in ps), key=lambda pc: -len(pc[0]))
    text = codes.fillna("").astype(str)
    for prefix, category in prefixes:
        result[result.isna() & text.str.startswith(prefix)] = category
    return result.astype(object).where(result.notna(), None)


def territory_epsg(communes) -> pd.Series:
    """EPSG of the SIRENE coordinates for every commune code (:data:`TERRITORY_EPSG`, else 2154)."""
    communes = pd.Series(communes, dtype=object).fillna("").astype(str)
    return communes.str[:3].map(TERRITORY_EPSG).fillna(2154).astype(int)


def _batches(path, columns, batch_size) -> Iterator[pd.DataFrame]:
    suffix = Path(str(path)).suffix.lower()
    if suffix == ".parquet":
        import pyarrow.parquet as pq

        parquet = pq.ParquetFile(path)
        present = [c for c in columns if c in parquet.schema_arrow.names]
        for batch in parquet.iter_batches(batch_size=batch_size, columns=present):
            yield batch.to_pandas()
    else:  # CSV, possibly zipped
        yield from pd.read_csv(path, usecols=lambda c: c in columns, dtype=str, chunksize=batch_size,
                               encoding="utf-8")


def read_sirene(path, communes: Iterable[str] | None = None, departments: Iterable[str] | None = None,
                categories: Mapping[str, Iterable[str]] | None = None, active: bool = True,
                keep_unclassified: bool = False, crs=None, nomenclature: str = "NAFRev2",
                batch_size: int = 500_000) -> gpd.GeoDataFrame:
    """
    Read SIRENE establishments as points with a facility category.

    The file is read in batches, so a department can be extracted from the national file with little memory.

    Parameters
    ----------
    path : str or Path
        ``StockEtablissement`` parquet (recommended) or CSV / zipped CSV.
    communes : iterable of str, optional
        Keep these commune codes (INSEE, e.g. ``"69123"``; Lyon, Paris and Marseille establishments carry the code of
        their arrondissement, 69381-69389, 75101-75120, 13201-13216).
    departments : iterable of str, optional
        Keep these departments (commune code prefixes: ``"69"``, ``"2A"``, ``"974"``).
    categories : mapping, optional
        ``{category: [NAF code or prefix]}``; default :data:`NAF_CATEGORIES`.
    active : bool
        Only open establishments.
    keep_unclassified : bool
        Keep establishments outside every category (``category`` None).
    crs : optional
        Output CRS. Default: the territory's projection when all rows share one, else EPSG:4326.
    nomenclature : str
        Value of ``nomenclatureActivitePrincipaleEtablissement`` to classify (``NAFRev2`` until December 2026).

    Returns
    -------
    GeoDataFrame
        Columns ``siret``, ``naf``, ``category``, ``name`` (sign, else usual name), ``commune``, ``geometry``.
    """
    communes = None if communes is None else {str(c) for c in communes}
    departments = None if departments is None else tuple(str(d) for d in departments)
    parts, read, unplaced, in_nomenclature, other = [], 0, 0, 0, {}
    for frame in _batches(path, COLUMNS, batch_size):
        read += len(frame)
        commune = frame["codeCommuneEtablissement"].astype("string")
        keep = pd.Series(True, index=frame.index)
        if communes is not None:
            keep &= commune.isin(communes).fillna(False)
        if departments is not None:
            keep &= commune.str.startswith(departments).fillna(False)
        if active:
            keep &= frame["etatAdministratifEtablissement"].eq("A")
        coded = frame["nomenclatureActivitePrincipaleEtablissement"]
        matches = coded.eq(nomenclature).fillna(False)
        for value, n in coded[keep & ~matches].value_counts().items():
            other[value] = other.get(value, 0) + int(n)
        keep &= matches
        in_nomenclature += int(keep.sum())
        frame = frame[keep.to_numpy()]
        if frame.empty:
            continue
        category = naf_category(frame["activitePrincipaleEtablissement"].to_numpy(), categories)
        category.index = frame.index
        if not keep_unclassified:
            frame, category = frame[category.notna()], category[category.notna()]
        x = pd.to_numeric(frame["coordonneeLambertAbscisseEtablissement"], errors="coerce")  # "[ND]" -> NaN
        y = pd.to_numeric(frame["coordonneeLambertOrdonneeEtablissement"], errors="coerce")
        placed = (x.notna() & y.notna()).to_numpy()
        unplaced += int((~placed).sum())
        frame, category, x, y = frame[placed], category[placed], x[placed], y[placed]
        if frame.empty:
            continue
        name = frame["enseigne1Etablissement"].where(frame["enseigne1Etablissement"].ne("[ND]"))
        if "denominationUsuelleEtablissement" in frame:
            name = name.fillna(frame["denominationUsuelleEtablissement"].where(
                frame["denominationUsuelleEtablissement"].ne("[ND]")))
        parts.append(pd.DataFrame({
            "siret": frame["siret"].astype(str).to_numpy(),
            "naf": frame["activitePrincipaleEtablissement"].to_numpy(),
            "category": category.to_numpy(), "name": name.to_numpy(),
            "commune": frame["codeCommuneEtablissement"].astype(str).to_numpy(),
            "x": x.to_numpy(dtype=float), "y": y.to_numpy(dtype=float)}))
    if read and not in_nomenclature and other:
        logger.warning("read_sirene: no selected row is coded in %s; found %s. Since January 2027 SIRENE uses "
                       "NAF 2025: pass nomenclature= and NAF 2025 categories=", nomenclature,
                       dict(sorted(other.items(), key=lambda kv: -kv[1])[:3]))
    logger.info("read_sirene: %d rows read, %d kept, %d without coordinates dropped", read,
                sum(len(p) for p in parts), unplaced)
    columns = ["siret", "naf", "category", "name", "commune"]
    if not parts:
        return gpd.GeoDataFrame(columns=columns, geometry=gpd.GeoSeries([]), crs=crs or "EPSG:2154")
    table = pd.concat(parts, ignore_index=True)
    epsg = territory_epsg(table["commune"])
    if crs is None:
        crs = f"EPSG:{epsg.iloc[0]}" if epsg.nunique() == 1 else "EPSG:4326"
    pieces = []
    for code, rows in table.groupby(epsg.to_numpy()):
        points = gpd.GeoDataFrame(rows[columns], geometry=gpd.points_from_xy(rows["x"], rows["y"]),
                                  crs=f"EPSG:{code}")
        pieces.append(points.to_crs(crs))
    result = pd.concat(pieces).sort_index()
    return gpd.GeoDataFrame(result, geometry="geometry", crs=crs).reset_index(drop=True)
