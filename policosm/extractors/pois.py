"""One-call extraction of points of interest (shops, services, amenities) from an OSM file."""

from __future__ import annotations

import os

import geopandas as gpd

from policosm.classes.pois import Pois

__all__ = ["facilities", "merge_facilities"]


def facilities(filename: str | os.PathLike, categories=None, project_to_meters: bool = False,
               epsg: int | None = None) -> gpd.GeoDataFrame:
    """
    Points of interest of an OSM file, one row per feature, with its 15-minute-city ``category``.

    Parameters
    ----------
    filename : path
    categories : mapping, optional
        ``{category: {OSM key: values or "*"}}``; default :data:`policosm.classes.pois.CATEGORIES`.
    project_to_meters, epsg :
        As in :func:`~policosm.extractors.buildings.buildings_polygons`.
    """
    handler = Pois(categories)
    handler.apply_file(filename)
    return handler.to_geodataframe(project_to_meters=project_to_meters, epsg=epsg)


def merge_facilities(*sources, distance: float = 50.0, names=None) -> gpd.GeoDataFrame:
    """
    Combine facility tables (OSM, SIRENE, BPE...) and drop duplicates: same category within *distance*.

    Sources are merged in order: a facility of a later source is dropped when a not-yet-matched facility of the same
    category from the earlier sources lies within *distance* metres (nearest pairs first, one-to-one). Put the most
    precise source first.

    Parameters
    ----------
    *sources : GeoDataFrame
        Each with a ``category`` column and point (or any) geometries, in any CRS.
    distance : float
        Matching distance in metres (the CRS of the first source must be projected).
    names : sequence of str, optional
        Source names for the ``source`` column (default ``source0``, ``source1``...).

    Returns
    -------
    GeoDataFrame
        Rows of every source kept, in the CRS of the first, with ``source`` and ``matched`` (the facility was found in
        a later source too). Other columns are kept when present (missing ones are NaN).
    """
    import numpy as np
    import pandas as pd

    if not sources:
        raise ValueError("give at least one facility table")
    names = list(names) if names is not None else [f"source{i}" for i in range(len(sources))]
    if len(names) != len(sources):
        raise ValueError("one name per source")
    crs = sources[0].crs
    if crs is None or crs.is_geographic:
        raise ValueError("the first source must use a projected CRS (metres)")
    merged = None
    for source, name in zip(sources, names):
        if "category" not in source.columns:
            raise ValueError(f"source {name!r} has no category column")
        table = source.to_crs(crs).copy()
        table["geometry"] = table.geometry.representative_point()
        table["source"] = name
        table["matched"] = False
        if merged is None:
            merged = table.reset_index(drop=True)
            continue
        table = table.reset_index(drop=True)
        drop = np.zeros(len(table), dtype=bool)
        for category, new in table.groupby("category"):
            old = merged[(merged["category"] == category) & ~merged["matched"]]
            if old.empty:
                continue
            pairs = gpd.sjoin_nearest(new[["geometry"]], old[["geometry"]], max_distance=distance,
                                      distance_col="_d")
            pairs = pairs.reset_index().rename(columns={"index": "_new"}).sort_values("_d")
            pairs = pairs.drop_duplicates("_new").drop_duplicates("index_right")
            drop[pairs["_new"].to_numpy()] = True
            merged.loc[pairs["index_right"].to_numpy(), "matched"] = True
        merged = pd.concat([merged, table[~drop]], ignore_index=True)
    return gpd.GeoDataFrame(merged, geometry="geometry", crs=crs)
