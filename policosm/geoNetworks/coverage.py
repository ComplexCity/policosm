"""
Isochrone coverage: how many isochrones cover each place of a city.

Draw the 15-minute isochrone of every building and pile the polygons up:
a place covered by many polygons can be reached quickly from many
buildings, a place covered by few is poorly served.  The pile height is
the **coverage score**, from 0 to the number of origins.

Computing tens of thousands of polygons and their overlay is not needed:
a place is inside the isochrone of origin *o* exactly when *o* reaches it
within the time limit.  So the score of a place is the number of origins
reaching it, which one bounded shortest-path search per origin gives for
every place of the network at once.

* the network is sampled every ``cell_size / 2`` metres along each edge
  (plus every node); the time at a sample is the time of the edge end it
  is reached from plus the fraction of the edge cost, so partially reached
  edges are handled like :class:`~policosm.geoNetworks.isochrone.IsochroneCalculator`;
* the isochrone polygon is the reached network widened by *buffer*
  metres, so a grid cell gets the highest score of the samples within
  *buffer* of its centre (cells far from any street are NaN).

:func:`coverage_by_mode` prepares one network per travel mode (foot,
bicycle, car with :func:`~policosm.geoNetworks.travel_time.car_travel_time`),
links the buildings to it with :func:`~policosm.geoNetworks.add_nodes.add_nodes`
and returns aligned grids, ready to compare with :func:`coverage_difference`.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from policosm._backend import distance_rows
from scipy.spatial import cKDTree

from policosm.geoNetworks.convert import nodes_from_edges, to_compact_graph, validate_edges

logger = logging.getLogger(__name__)

__all__ = ["IsochroneCoverage", "isochrone_coverage", "coverage_by_mode", "coverage_difference"]


@dataclass
class IsochroneCoverage:
    """
    Result of :func:`isochrone_coverage`.

    Attributes
    ----------
    grid : numpy.ndarray
        Coverage score per cell, shape ``(rows, columns)``; row 0 is the
        southern row (plot with ``origin="lower"``).  NaN: no street within
        *buffer*.
    bounds : tuple
        ``(minx, miny, maxx, maxy)`` of the grid in the CRS of the network.
    cell_size : float
    crs : pyproj.CRS
    threshold_s : float
    total : float
        Maximum possible score (number of origins, or sum of their weights).
    samples : GeoDataFrame
        Network sample points with their ``score``.
    node_score : pandas.Series
        Score of every network node.
    """

    grid: np.ndarray
    bounds: tuple
    cell_size: float
    crs: object
    threshold_s: float
    total: float
    samples: gpd.GeoDataFrame = field(repr=False)
    node_score: pd.Series = field(repr=False)
    label: str = ""

    @property
    def share(self) -> np.ndarray:
        """Grid of scores divided by :attr:`total` (0..1)."""
        return self.grid / self.total if self.total else self.grid * np.nan

    @property
    def extent(self) -> tuple:
        """``(left, right, bottom, top)`` for ``matplotlib.pyplot.imshow``."""
        minx, miny, maxx, maxy = self.bounds
        return minx, maxx, miny, maxy

    def cell_centres(self) -> tuple[np.ndarray, np.ndarray]:
        """x and y coordinates of the cell centres, arrays shaped like :attr:`grid`."""
        rows, cols = self.grid.shape
        minx, miny = self.bounds[:2]
        xs = minx + (np.arange(cols) + 0.5) * self.cell_size
        ys = miny + (np.arange(rows) + 0.5) * self.cell_size
        return np.meshgrid(xs, ys)

    def to_cells(self, dropna: bool = True) -> gpd.GeoDataFrame:
        """Grid cells as square polygons with ``score`` and ``share`` columns."""
        x, y = self.cell_centres()
        half = self.cell_size / 2.0
        frame = pd.DataFrame({"x": x.ravel(), "y": y.ravel(), "score": self.grid.ravel()})
        if dropna:
            frame = frame[frame["score"].notna()]
        frame["share"] = frame["score"] / self.total if self.total else np.nan
        frame = frame.reset_index(drop=True)
        x0, y0 = frame["x"].to_numpy(), frame["y"].to_numpy()
        boxes = shapely.box(x0 - half, y0 - half, x0 + half, y0 + half)
        return gpd.GeoDataFrame(frame, geometry=boxes, crs=self.crs)

    def to_polygons(self, bins: int | Sequence[float] = 5, share: bool = True) -> gpd.GeoDataFrame:
        """
        Coverage classes as polygons (to overlay on a map).

        Parameters
        ----------
        bins : int or sequence of float
            Number of equal-width classes, or class edges.
        share : bool
            Classes on the share (0..1) instead of the raw score.

        Returns
        -------
        GeoDataFrame
            One (multi)polygon per non-empty class: ``lower``, ``upper``.
        """
        cells = self.to_cells()
        values = cells["share"] if share else cells["score"]
        if isinstance(bins, int):
            top = 1.0 if share else self.total
            edges = np.linspace(0.0, top, bins + 1)
        else:
            edges = np.asarray(bins, dtype=float)
        if len(edges) < 2 or np.any(np.diff(edges) <= 0):
            raise ValueError("bins must be a positive int or increasing class edges")
        classes = np.clip(np.searchsorted(edges, values.to_numpy(), side="right") - 1, 0, len(edges) - 2)
        rows = []
        for k in np.unique(classes):
            geometry = shapely.coverage_union_all(cells.geometry.to_numpy()[classes == k])
            rows.append({"lower": edges[k], "upper": edges[k + 1], "geometry": geometry})
        return gpd.GeoDataFrame(rows, columns=["lower", "upper", "geometry"], geometry="geometry", crs=self.crs)

    def score_at(self, points) -> pd.Series:
        """Score of the cells containing *points* (GeoSeries / GeoDataFrame in the same CRS)."""
        geoms = points.geometry if isinstance(points, gpd.GeoDataFrame) else points
        rows, cols = self.grid.shape
        minx, miny = self.bounds[:2]
        ix = np.floor((shapely.get_x(geoms.to_numpy()) - minx) / self.cell_size).astype(int)
        iy = np.floor((shapely.get_y(geoms.to_numpy()) - miny) / self.cell_size).astype(int)
        inside = (ix >= 0) & (ix < cols) & (iy >= 0) & (iy < rows)
        values = np.full(len(geoms), np.nan)
        values[inside] = self.grid[iy[inside], ix[inside]]
        return pd.Series(values, index=geoms.index, name="score")

    def plot(self, ax=None, share: bool = True, cmap: str = "magma", vmax: float | None = None, **kwargs):
        """
        Draw the grid with matplotlib.

        ``share=True`` plots the share of origins (0..1), else the raw score.
        The colour scale runs from 0 to *vmax*, by default the highest value
        of this grid (so a mode with small isochrones is not drawn black);
        pass ``vmax=1`` to compare modes on one absolute scale.
        """
        import matplotlib.pyplot as plt

        if ax is None:
            _, ax = plt.subplots(figsize=(8, 8))
        values = self.share if share else self.grid
        if vmax is None:
            vmax = float(np.nanmax(values)) if np.isfinite(values).any() else 1.0
        image = ax.imshow(values, origin="lower", extent=self.extent, cmap=cmap, vmin=0, vmax=vmax or 1.0,
                          **kwargs)
        ax.set_title(self.label or f"{self.threshold_s / 60:g} min coverage")
        ax.set_axis_off()
        return image


def _samples(edges: gpd.GeoDataFrame, cost: np.ndarray, spacing: float) -> dict:
    """Sample points along edges: coordinates, edge position and fraction of the edge."""
    geoms = edges.geometry.to_numpy()
    lengths = shapely.length(geoms)
    counts = np.maximum(1, np.ceil(lengths / spacing).astype(np.int64))
    edge_pos = np.repeat(np.arange(len(edges)), counts)
    starts = np.repeat(np.cumsum(counts) - counts, counts)
    fraction = (np.arange(counts.sum()) - starts + 0.5) / counts[edge_pos]
    points = shapely.line_interpolate_point(geoms[edge_pos], fraction, normalized=True)
    return {"x": shapely.get_x(points), "y": shapely.get_y(points), "edge": edge_pos, "fraction": fraction,
            "cost": cost[edge_pos]}


def isochrone_coverage(edges: gpd.GeoDataFrame, origins: Iterable, threshold_s: float = 900.0,
                       weight: str | None = "time", directed: bool = False,
                       origin_weights: Iterable[float] | None = None, cell_size: float = 50.0,
                       buffer: float | None = None, bounds: Sequence[float] | None = None,
                       batch_size: int = 128, label: str = "", backend: str = "auto") -> IsochroneCoverage:
    """
    Pile up the isochrones of *origins* and count the overlaps on a grid.

    Parameters
    ----------
    edges : GeoDataFrame
        Edge table in a projected (metric) CRS, with the *weight* column.
    origins : iterable
        Origin node ids (e.g. ``mapping["node_id"]`` of
        :func:`~policosm.geoNetworks.add_nodes.add_nodes` for buildings).
        Repeated ids count several times.
    threshold_s : float
        Isochrone limit, in the unit of *weight* (seconds for ``time``).
    weight : str or None
        Edge cost column (``None``: geometry length, *threshold_s* in metres).
    directed : bool
        Rows are arcs ``u -> v`` (one-way streets).
    origin_weights : iterable of float, optional
        Weight of every origin (e.g. dwellings or population); default 1.
    cell_size : float
        Grid resolution in metres.
    buffer : float, optional
        Width (m) of the isochrone polygon around the reached network;
        default *cell_size*.
    bounds : (minx, miny, maxx, maxy), optional
        Grid extent; default the extent of *edges*.  Give the same bounds
        to compare several networks cell by cell.
    batch_size : int
        Origins processed together (memory ~ batch_size x network size).
    label : str
        Title of the result.
    backend : {'auto', 'scipy', 'graph_tool'}
        Shortest-path engine (``auto``: graph-tool when installed).

    Returns
    -------
    IsochroneCoverage
    """
    validate_edges(edges, require_projected=True)
    if threshold_s is None or threshold_s < 0:
        raise ValueError("threshold_s must be a non-negative number")
    if cell_size <= 0:
        raise ValueError("cell_size must be positive")
    buffer = float(cell_size if buffer is None else buffer)
    if buffer < 0:
        raise ValueError("buffer must be non-negative")
    origins = list(origins)
    if not origins:
        raise ValueError("at least one origin is needed")
    weights = np.ones(len(origins)) if origin_weights is None else np.asarray(list(origin_weights), dtype=float)
    if weights.shape != (len(origins),) or np.any(~np.isfinite(weights)) or np.any(weights < 0):
        raise ValueError("origin_weights must give one non-negative value per origin")

    graph = to_compact_graph(edges, weight=weight, directed=directed)
    unknown = [o for o in origins if o not in graph.position]
    if unknown:
        raise KeyError(f"unknown origin node(s): {unknown[:5]}")
    source_index = graph.index_of(origins)
    sources, inverse = np.unique(source_index, return_inverse=True)
    source_weight = np.bincount(inverse, weights=weights)

    cost = edges.geometry.length.to_numpy(dtype=float) if weight is None else edges[weight].to_numpy(dtype=float)
    spacing = cell_size / 2.0
    samples = _samples(edges, cost, spacing)
    s_u = graph.index_of(edges["u"].to_numpy()[samples["edge"]])
    s_v = graph.index_of(edges["v"].to_numpy()[samples["edge"]])
    s_before = samples["fraction"] * samples["cost"]
    s_after = (1.0 - samples["fraction"]) * samples["cost"]

    node_score = np.zeros(graph.n)
    sample_score = np.zeros(len(s_u))
    step = max(1, min(int(batch_size), int(4e7 // max(1, len(s_u), graph.n))))
    for start in range(0, len(sources), step):
        batch = sources[start:start + step]
        w = source_weight[start:start + step]
        dist = distance_rows(graph, batch, limit=threshold_s, backend=backend)
        node_score += w @ (dist <= threshold_s)
        reached = dist[:, s_u] + s_before <= threshold_s
        if not directed:
            reached |= dist[:, s_v] + s_after <= threshold_s
        sample_score += w @ reached
        logger.debug("coverage: %d / %d origins", min(start + step, len(sources)), len(sources))

    nodes = nodes_from_edges(edges)
    node_xy = nodes.reindex(graph.node_ids)[["x", "y"]].to_numpy(dtype=float)
    xs = np.concatenate([node_xy[:, 0], samples["x"]])
    ys = np.concatenate([node_xy[:, 1], samples["y"]])
    scores = np.concatenate([node_score, sample_score])
    keep = np.isfinite(xs) & np.isfinite(ys)
    xs, ys, scores = xs[keep], ys[keep], scores[keep]

    if bounds is None:
        minx, miny, maxx, maxy = edges.total_bounds
    else:
        minx, miny, maxx, maxy = map(float, bounds)
    cols = max(1, math.ceil((maxx - minx) / cell_size))
    rows = max(1, math.ceil((maxy - miny) / cell_size))
    grid = np.full(rows * cols, np.nan)
    if len(xs):
        cx = minx + (np.arange(cols) + 0.5) * cell_size
        cy = miny + (np.arange(rows) + 0.5) * cell_size
        gx, gy = np.meshgrid(cx, cy)
        pairs = cKDTree(np.column_stack([xs, ys])).sparse_distance_matrix(
            cKDTree(np.column_stack([gx.ravel(), gy.ravel()])), buffer, output_type="ndarray")
        if len(pairs):
            best = pd.Series(scores[pairs["i"]]).groupby(pairs["j"]).max()
            grid[best.index.to_numpy()] = best.to_numpy()
    grid = grid.reshape(rows, cols)

    sample_frame = gpd.GeoDataFrame({"score": scores}, geometry=gpd.points_from_xy(xs, ys), crs=edges.crs)
    return IsochroneCoverage(grid=grid, bounds=(minx, miny, minx + cols * cell_size, miny + rows * cell_size),
                             cell_size=float(cell_size), crs=edges.crs, threshold_s=float(threshold_s),
                             total=float(weights.sum()), samples=sample_frame,
                             node_score=pd.Series(node_score, index=pd.Index(graph.node_ids, name="node_id"),
                                                  name="score"),
                             label=label)


def coverage_by_mode(edges: gpd.GeoDataFrame, origins, nodes: gpd.GeoDataFrame | None = None,
                     modes: Sequence[str] = ("foot", "bicycle", "motorcar"), threshold_s: float = 900.0,
                     directed: bool = False, origin_weights: Iterable[float] | None = None,
                     speeds_m_s: Mapping[str, float] | None = None, car_options: Mapping | None = None,
                     access_speed_m_s: float = 1.33, cell_size: float = 50.0, buffer: float | None = None,
                     batch_size: int = 128, travel_times: Mapping | None = None) -> dict[str, IsochroneCoverage]:
    """
    Isochrone coverage of the same origins for several travel modes, on one grid.

    For every mode: keep the edges open to it
    (:func:`~policosm.geoNetworks.filter.filter_by_mode`), link the origin
    points to the nearest of them (:func:`~policosm.geoNetworks.add_nodes.add_nodes`;
    the branch is walked at *access_speed_m_s*), compute travel times
    (constant speed for foot and bicycle, :func:`~policosm.geoNetworks.travel_time.car_travel_time`
    for cars) and run :func:`isochrone_coverage`.

    The parameters not described below are those of :func:`isochrone_coverage`.

    Parameters
    ----------
    edges : GeoDataFrame
        Road edge table with ``foot``, ``bicycle``, ``motorcar`` columns
        (``roads_network``); use ``directed=True`` with a directed
        extract so that one-way streets are respected.
    origins : GeoSeries or GeoDataFrame
        Origin points, e.g. building centroids, in the CRS of *edges*.
    nodes : GeoDataFrame, optional
        Node table with traffic controls (``control`` column) for cars.
    modes : sequence of {'foot', 'bicycle', 'motorcar'}
    speeds_m_s : mapping, optional
        Constant speed per mode for foot and bicycle
        (default :data:`~policosm.geoNetworks.travel_time.DEFAULT_SPEEDS_M_S`).
    car_options : mapping, optional
        Keyword arguments of :func:`~policosm.geoNetworks.travel_time.car_travel_time`.
    access_speed_m_s : float
        Speed on the branch between an origin and the street.
    travel_times : mapping, optional
        ``{name: function}`` replacing the travel time model: each function takes the street table of its mode
        and returns it with a ``time`` column, and may drop rows (e.g. arcs too steep for a profile). A name that
        is not a mode is ``"<mode>:<label>"``, e.g. ``{"foot:frail": lambda e: walk_energy(e, "frail")}``
        (:mod:`policosm.geoNetworks.energy`); it is computed in addition to *modes*. Use arcs from
        :func:`~policosm.geoNetworks.grades.to_arcs` and ``directed=True`` so that uphill and downhill differ.

    Returns
    -------
    dict
        ``{mode: IsochroneCoverage}`` (plus one entry per extra name of *travel_times*), all on the same grid.
    """
    from policosm.geoNetworks.add_nodes import add_nodes
    from policosm.geoNetworks.filter import MODES, filter_by_mode
    from policosm.geoNetworks.travel_time import add_travel_time, car_travel_time

    validate_edges(edges, require_projected=True)
    travel_times = dict(travel_times or {})
    runs = [(m, m) for m in modes] + [(name, name.split(":")[0]) for name in travel_times if name not in modes]
    unknown = [m for _, m in runs if m not in MODES]
    if unknown:
        raise ValueError(f"unknown mode(s) {unknown}; use {MODES}")
    if access_speed_m_s <= 0:
        raise ValueError("access_speed_m_s must be positive")
    points = origins.geometry if isinstance(origins, gpd.GeoDataFrame) else origins
    if points.crs is not None and edges.crs is not None and points.crs != edges.crs:
        points = points.to_crs(edges.crs)
    weights = None if origin_weights is None else np.asarray(list(origin_weights), dtype=float)
    bounds = tuple(edges.total_bounds)
    results = {}
    for name, mode in runs:
        network = filter_by_mode(edges, mode)
        if len(network) == 0:
            raise ValueError(f"no edge is open to {mode}")
        linked, mapping = add_nodes(network, points, directed=directed, connector_attributes={"_branch": True})
        if "_branch" not in linked.columns:  # every origin lies on the network: no connector
            linked = linked.assign(_branch=False)
        branch = linked["_branch"].eq(True).to_numpy()
        streets = linked.loc[~branch].drop(columns="_branch")
        if name in travel_times:
            streets = travel_times[name](streets)
            if "time" not in streets.columns:
                raise KeyError(f"travel_times[{name!r}] must return a 'time' column")
        elif mode == "motorcar":
            streets = car_travel_time(streets, nodes, directed=directed, **dict(car_options or {}))
        else:
            speed = (speeds_m_s or {}).get(mode)
            streets = add_travel_time(streets, mode=mode, speed_m_s=speed)
        branches = linked.loc[branch].drop(columns="_branch")
        if name in travel_times:  # keep only the branches still attached to the remaining streets
            kept = pd.unique(np.concatenate([streets["u"].to_numpy(), streets["v"].to_numpy()]))
            branches = branches[branches["u"].isin(kept) | branches["v"].isin(kept)]
        branches = branches.assign(time=branches.geometry.length.to_numpy() / access_speed_m_s)
        timed = pd.concat([streets, branches])
        linked_points = mapping["node_id"].notna().to_numpy().copy()
        if name in travel_times:  # origins whose street was dropped are not counted
            present = pd.unique(np.concatenate([timed["u"].to_numpy(), timed["v"].to_numpy()]))
            linked_points &= mapping["node_id"].isin(present).to_numpy()
        origin_ids = mapping["node_id"].to_numpy()[linked_points]
        results[name] = isochrone_coverage(
            timed, origin_ids, threshold_s=threshold_s, weight="time", directed=directed,
            origin_weights=None if weights is None else weights[linked_points], cell_size=cell_size,
            buffer=buffer, bounds=bounds, batch_size=batch_size, label=f"{name}, {threshold_s / 60:g} min")
        logger.info("coverage %s: %d origins", name, int(linked_points.sum()))
    return results


def coverage_difference(a: IsochroneCoverage, b: IsochroneCoverage, share: bool = True) -> np.ndarray:
    """
    Cell-by-cell difference ``a - b`` of two coverages on the same grid.

    With ``share=True`` (default) the shares (0..1) are compared, so
    coverages with different totals stay comparable.
    """
    if a.grid.shape != b.grid.shape or not np.allclose(a.bounds, b.bounds) or a.cell_size != b.cell_size:
        raise ValueError("coverages must share the same grid (use the same bounds and cell_size)")
    return (a.share - b.share) if share else (a.grid - b.grid)
