"""
Facilities within reach of every building: the counts behind a 15-minute city.

:func:`facility_counts` answers "how many facilities of each category can be reached from this place within T?" for
millions of places. It searches *from the facilities* (on the reversed network when arcs are directed): the
facilities within T of a place are exactly the facilities whose search reaches it, and there are far fewer facility
nodes than buildings. Places and facilities sharing a node are searched once.

:func:`fifteen_minute_score` turns the counts into a score (categories present within T), and :func:`tiles` with
:func:`facility_counts_tiled` splits a large region (a country, Europe) into square tiles with a buffer as wide as a
trip of T, so that every search stays local and memory stays bounded.

Typical workflow::

    network, building_nodes, facility_nodes = link_places(walk_arcs, buildings, pois, mode="foot")
    network = walk_energy(network, "older").query("feasible")       # or add_travel_time
    counts = facility_counts(network, building_nodes, facility_nodes, pois["category"], threshold=900,
                             directed=True)
    score = fifteen_minute_score(counts)
"""

from __future__ import annotations

import logging
import math
from typing import Iterable, Iterator

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import Point, box

from policosm._backend import distance_rows, reversed_graph
from policosm.geoNetworks.convert import to_compact_graph, validate_edges

logger = logging.getLogger(__name__)

__all__ = ["link_places", "facility_counts", "fifteen_minute_score", "tiles", "facility_counts_tiled"]


def link_places(edges: gpd.GeoDataFrame, origins, facilities, max_distance: float | None = 200.0,
                directed: bool = False, mode: str | None = None, crs=None):
    """
    Link origins and facilities to the streets in one pass.

    Both sets snap to the original streets only: linking them one after the other would let facilities snap onto
    the connectors of the buildings, which changes with the set of buildings (and with tiles).

    Returns ``(network, origin_nodes, facility_nodes)``, the node Series indexed like the inputs.
    """
    from policosm.geoNetworks.add_nodes import connect_points

    def series(places):
        if isinstance(places, gpd.GeoDataFrame):
            return places.geometry
        if isinstance(places, gpd.GeoSeries):
            return places
        places = [places] if isinstance(places, tuple) else list(places)
        return gpd.GeoSeries([Point(p) if isinstance(p, (tuple, list)) else p for p in places],
                             crs=crs if crs is not None else edges.crs)

    o, f = series(origins), series(facilities)
    if o.crs is None:
        o = o.set_crs(crs if crs is not None else edges.crs)
    if f.crs is None:
        f = f.set_crs(crs if crs is not None else edges.crs)
    both = pd.concat([o.to_crs(edges.crs).reset_index(drop=True), f.to_crs(edges.crs).reset_index(drop=True)],
                     ignore_index=True)
    network, nodes = connect_points(edges, both, max_distance=max_distance, directed=directed, mode=mode)
    o_nodes = pd.Series(nodes.to_numpy()[:len(o)], index=o.index, name="node_id")
    f_nodes = pd.Series(nodes.to_numpy()[len(o):], index=f.index, name="node_id")
    return network, o_nodes, f_nodes


def facility_counts(edges: gpd.GeoDataFrame, origins, facilities, categories=None, threshold: float = 900.0,
                    weight: str | None = "time", directed: bool = False, backend: str = "auto",
                    batch_size: int = 64) -> pd.DataFrame:
    """
    Number of facilities of each category reachable from every origin within *threshold*.

    Parameters
    ----------
    edges : GeoDataFrame
        Network with the *weight* column (e.g. ``time`` in seconds), origins and facilities already on it
        (:func:`~policosm.geoNetworks.add_nodes.connect_points`).
    origins : sequence or Series of node ids
        Node of every origin (buildings); NaN (not linked) gives NaN counts. The result keeps its index.
    facilities : sequence or Series of node ids
        Node of every facility; NaN ones are ignored.
    categories : sequence, optional
        Category of every facility (e.g. "school", "doctor"); one column per category. Default: one column
        ``all``.
    threshold : float
        Travel limit in the unit of *weight*.
    directed : bool
        Rows are arcs: the time counted is from the origin to the facility.
    backend : {'auto', 'scipy', 'graph_tool'}
    batch_size : int
        Facility nodes searched together (memory ~ batch_size x network nodes).

    Returns
    -------
    DataFrame
        Indexed like *origins*, one column per category (sorted), float counts (NaN for unlinked origins).
    """
    validate_edges(edges)
    if threshold is None or threshold < 0:
        raise ValueError("threshold must be a non-negative number")
    origins = origins if isinstance(origins, pd.Series) else pd.Series(list(origins))
    facilities = facilities if isinstance(facilities, pd.Series) else pd.Series(list(facilities))
    if categories is None:
        categories = pd.Series("all", index=facilities.index)
    else:
        categories = pd.Series(np.asarray(list(categories), dtype=object), index=facilities.index)
        if len(categories) != len(facilities):
            raise ValueError("categories must have one value per facility")
    linked = facilities.notna()
    table = pd.DataFrame({"node": facilities[linked].to_numpy(), "category": categories[linked].to_numpy()})
    names = sorted(pd.unique(categories.dropna().astype(str)))

    graph = to_compact_graph(edges, weight=weight, directed=directed)
    search = reversed_graph(graph)  # facility -> origin on reversed arcs = origin -> facility
    unknown = [n for n in pd.unique(np.r_[table["node"].to_numpy(), origins.dropna().to_numpy()])
               if n not in graph.position]
    if unknown:
        raise KeyError(f"unknown node(s): {unknown[:5]}")

    counts = np.zeros((graph.n, len(names)))
    if len(table):
        table["column"] = table["category"].astype(str).map({name: i for i, name in enumerate(names)})
        table["index"] = graph.index_of(table["node"].to_numpy())
        # facilities sharing a node: one search, weighted by their number per category
        per_node = table.groupby(["index", "column"]).size().unstack(fill_value=0)
        sources = per_node.index.to_numpy()
        weights = np.zeros((len(sources), len(names)))
        weights[:, per_node.columns.to_numpy()] = per_node.to_numpy()
        step = max(1, int(batch_size))
        for start in range(0, len(sources), step):
            rows = distance_rows(search, sources[start:start + step], limit=threshold, backend=backend)
            counts += (rows <= threshold).T.astype(float) @ weights[start:start + step]
            logger.debug("facility_counts: %d / %d facility nodes", min(start + step, len(sources)), len(sources))

    result = pd.DataFrame(np.nan, index=origins.index, columns=names)
    has_node = origins.notna().to_numpy()
    if has_node.any():
        result.loc[has_node, :] = counts[graph.index_of(origins[has_node].to_numpy())]
    return result


def fifteen_minute_score(counts: pd.DataFrame, minimum=1, categories: Iterable[str] | None = None) -> pd.Series:
    """
    Share of categories with at least *minimum* facilities within reach (1.0: every service within 15 minutes).

    *minimum* may be one number or ``{category: number}``; *categories* selects the columns (default all).
    """
    columns = list(categories) if categories is not None else list(counts.columns)
    missing = [c for c in columns if c not in counts.columns]
    if missing:
        raise KeyError(f"unknown categories: {missing}")
    if not columns:
        raise ValueError("no category to score")
    need = pd.Series(minimum if isinstance(minimum, dict) else {c: minimum for c in columns}).reindex(columns)
    if need.isna().any():
        raise ValueError("minimum must give a number for every category")
    present = counts[columns].ge(need.to_numpy(), axis=1).astype(float)
    score = present.mean(axis=1)
    score[counts[columns].isna().any(axis=1)] = np.nan
    return score.rename("score")


def tiles(bounds, size: float, buffer: float) -> Iterator[tuple]:
    """
    Square tiles covering *bounds* ``(minx, miny, maxx, maxy)``: yields ``(core, extended)`` polygons.

    Count the origins of the *core* on the network and facilities clipped to *extended* (core plus *buffer*, at
    least the distance travelled in the time threshold, e.g. 1.4 m/s x 900 s = 1,260 m on foot).
    """
    if size <= 0 or buffer < 0:
        raise ValueError("size must be positive and buffer non-negative")
    minx, miny, maxx, maxy = map(float, bounds)
    for i in range(max(1, math.ceil((maxx - minx) / size))):
        for j in range(max(1, math.ceil((maxy - miny) / size))):
            x0, y0 = minx + i * size, miny + j * size
            yield (box(x0, y0, min(x0 + size, maxx), min(y0 + size, maxy)),
                   box(x0 - buffer, y0 - buffer, min(x0 + size, maxx) + buffer, min(y0 + size, maxy) + buffer))


def facility_counts_tiled(edges: gpd.GeoDataFrame, origins: gpd.GeoSeries, facilities: gpd.GeoSeries,
                          categories=None, threshold: float = 900.0, tile_size: float = 10_000.0,
                          buffer: float | None = None, travel_time=None, directed: bool = False,
                          mode: str | None = None, max_distance: float | None = 200.0, backend: str = "auto",
                          batch_size: int = 64) -> pd.DataFrame:
    """
    :func:`facility_counts` for a large region, tile by tile.

    For every tile: clip the network to the tile plus *buffer*, link the origins of the tile core and the
    facilities of the extended tile (:func:`link_places`), compute travel times
    with *travel_time* (a function of the edge table returning a ``time`` column; default 1.33 m/s walking), count.

    The parameters not described below are those of :func:`facility_counts` and ``connect_points``.

    Parameters
    ----------
    edges : GeoDataFrame
        Network of the region (projected CRS).
    origins, facilities : GeoSeries (or GeoDataFrame)
        Points or polygons in any CRS (reprojected to the network CRS).
    buffer : float, optional
        Tile margin in metres (default ``threshold * 1.4``, a walk; use more for bicycles or cars).

    Returns
    -------
    DataFrame
        Indexed like *origins*, one column per category.
    """
    from policosm.geoNetworks.travel_time import add_travel_time

    validate_edges(edges, require_projected=True)
    to_series = lambda g: (g.geometry if isinstance(g, gpd.GeoDataFrame) else g).to_crs(edges.crs)  # noqa: E731
    origins, facilities = to_series(origins), to_series(facilities)
    cats = pd.Series("all", index=facilities.index) if categories is None else pd.Series(
        np.asarray(list(categories), dtype=object), index=facilities.index)
    names = sorted(pd.unique(cats.dropna().astype(str)))
    buffer = threshold * 1.4 if buffer is None else float(buffer)
    travel_time = travel_time or (lambda e: add_travel_time(e, speed_m_s=1.33))
    o_points = origins.representative_point()
    f_points = facilities.representative_point()
    result = pd.DataFrame(np.nan, index=origins.index, columns=names)
    if not len(o_points):
        return result
    # every origin belongs to exactly one tile (no loss or double count on tile borders)
    minx, miny = o_points.total_bounds[:2]
    tile_i = np.floor((o_points.x.to_numpy() - minx) / tile_size).astype(int)
    tile_j = np.floor((o_points.y.to_numpy() - miny) / tile_size).astype(int)
    edge_index = edges.sindex
    for k, ((i, j), members) in enumerate(pd.Series(o_points.index).groupby([tile_i, tile_j])):
        x0, y0 = minx + i * tile_size, miny + j * tile_size
        extended = box(x0 - buffer, y0 - buffer, x0 + tile_size + buffer, y0 + tile_size + buffer)
        local = edges.iloc[edge_index.query(extended, predicate="intersects")]
        if not len(local):
            continue
        in_core = members.to_numpy()
        in_ext = f_points.index[f_points.intersects(extended)]
        network, o_nodes, f_nodes = link_places(local, o_points.loc[in_core], f_points.loc[in_ext],
                                                max_distance=max_distance, directed=directed, mode=mode)
        counts = facility_counts(travel_time(network), o_nodes, f_nodes, cats.loc[in_ext], threshold=threshold,
                                 weight="time", directed=directed, backend=backend, batch_size=batch_size)
        counts = counts.reindex(columns=names)
        linked = o_nodes.notna().to_numpy()
        counts.loc[linked] = counts.loc[linked].fillna(0.0)  # categories absent from this tile
        result.loc[counts.index] = counts.to_numpy()
        logger.info("tile %d: %d origins, %d facilities", k, len(in_core), len(in_ext))
    return result
