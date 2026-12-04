"""One call extraction of a road network from an OSM file."""

from __future__ import annotations

import os

import geopandas as gpd

from policosm.classes.roads import Roads

__all__ = ['roads_network']


def roads_network(filename: str | os.PathLike, directed: bool = False, country_iso3: str = 'zzz',
                  simplify: bool = False, project_to_meters: bool = True, epsg: int | None = None,
                  level_bounds: tuple[int, int] = (2, 8)) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """
    Extract the road network of an ``.osm`` / ``.osm.pbf`` file.

    Parameters
    ----------
    filename : path
    directed : bool
        One arc per allowed direction (see :class:`policosm.classes.roads.Roads`).
    country_iso3 : str
        Country code for access, width and cycling rules.
    simplify : bool
        Merge degree-2 chains into single edges (adds a ``path`` column).
    project_to_meters : bool
        Project to the most accurate metric CRS (ignored when *epsg* is given).
    epsg : int, optional
        Target CRS.
    level_bounds : (int, int)
        Lowest and highest road level kept (see :mod:`policosm.utils.levels`).

    Returns
    -------
    tuple
        ``(edges, nodes)`` GeoDataFrames.
    """
    low, high = level_bounds
    if low > high:
        raise ValueError(f'level_bounds must be (low, high), got {level_bounds!r}')
    roads = Roads(directed=directed, country_iso3=country_iso3, level_lower_bound=low, level_upper_bound=high)
    roads.apply_file(filename)
    roads.osm_to_dataframes(project_to_meters=project_to_meters or epsg is not None,
                            project_overwrite_epsg=epsg)
    if simplify and len(roads.dfe):
        roads.processing_simplify()
    return roads.dfe, roads.dfv
