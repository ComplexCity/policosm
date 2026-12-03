"""
Elevation profiles and grades of network edges.

:func:`add_grades` samples the ground elevation every ``spacing`` metres along each edge (see
:mod:`policosm.geoFunctions.elevation` for the sources), smooths the profile and adds

* ``ele_u``, ``ele_v``: elevation of the first and last point (m);
* ``climb``, ``descent``: total ascent and descent from u to v along the geometry (m, both >= 0);
* ``grade``: net grade from u to v, ``(ele_v - ele_u) / length`` (0.05 = 5 % uphill);
* ``max_grade``: steepest absolute grade between two consecutive samples of the smoothed profile.

Values are measured in the direction of the geometry (u to v). An undirected edge walked from v to u swaps
``climb`` and ``descent`` and changes the sign of ``grade``: use :func:`oriented_terrain`.

Bridges and tunnels cross the terrain instead of following it: their profile becomes a straight line between
the two ends. By default (``flat="auto"``) the ``bridge`` and ``tunnel`` columns of
:class:`policosm.classes.roads.Roads` are used. The ends of a bridge or tunnel still read the terrain: a tunnel
mouth is on the ground, but a node in the middle of a long bridge reads the valley below it.
"""

from __future__ import annotations

import logging

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from policosm.geoFunctions.elevation import ElevationProvider, elevation_at

logger = logging.getLogger(__name__)

TERRAIN_COLUMNS = ("ele_u", "ele_v", "climb", "descent", "grade", "max_grade")


def _sample_distances(lengths: np.ndarray, spacing: float) -> tuple[np.ndarray, np.ndarray]:
    """Distances along each line: 0, spacing, 2*spacing, ... and the end. Returns (edge position, distance)."""
    counts = np.maximum(np.ceil(lengths / spacing).astype(int), 1) + 1
    positions = np.repeat(np.arange(len(lengths)), counts)
    starts = np.repeat(np.cumsum(counts) - counts, counts)
    steps = np.arange(counts.sum()) - starts
    distances = np.minimum(steps * spacing, lengths[positions])
    return positions, distances


def _smooth(z: np.ndarray, window: int) -> np.ndarray:
    """Moving average of the interior samples; the two ends keep their value so that edges stay connected."""
    if window <= 1 or len(z) <= 2:
        return z
    kernel = np.ones(window) / window
    padded = np.pad(z, window // 2, mode="edge")
    smoothed = np.convolve(padded, kernel, mode="valid")[:len(z)]
    smoothed[0], smoothed[-1] = z[0], z[-1]
    return smoothed


def _fill(z: np.ndarray, d: np.ndarray) -> np.ndarray:
    """Interpolate missing samples from their neighbours along the profile (nan if none is known)."""
    known = ~np.isnan(z)
    if known.all() or not known.any():
        return z
    return np.interp(d, d[known], z[known])


def edge_profiles(edges: gpd.GeoDataFrame, provider: ElevationProvider | str = "auto", spacing: float = 10.0
                  ) -> pd.DataFrame:
    """
    Raw elevation samples along every edge: one row per sample with ``edge`` (index label), ``distance``
    from u (m), ``x``, ``y`` and ``elevation`` (``nan`` where the provider has no data).
    """
    if edges.crs is None or not edges.crs.is_projected:
        raise ValueError("edges need a projected CRS in metres")
    if spacing <= 0:
        raise ValueError("spacing must be positive")
    geometry = edges.geometry.to_numpy()
    lengths = shapely.length(geometry)
    positions, distances = _sample_distances(lengths, spacing)
    points = shapely.line_interpolate_point(geometry[positions], distances)
    x, y = shapely.get_x(points), shapely.get_y(points)
    z = elevation_at(np.column_stack([x, y]), provider=provider, crs=edges.crs).to_numpy()
    return pd.DataFrame({"edge": edges.index.to_numpy()[positions], "position": positions, "distance": distances,
                         "x": x, "y": y, "elevation": z})


def add_grades(edges: gpd.GeoDataFrame, provider: ElevationProvider | str = "auto", spacing: float = 10.0,
               smooth: float = 30.0, flat="auto", profiles: pd.DataFrame | None = None) -> gpd.GeoDataFrame:
    """
    Add the terrain columns ``ele_u, ele_v, climb, descent, grade, max_grade`` to an edge table.

    Parameters
    ----------
    edges : GeoDataFrame
        Edges in a projected CRS (metres), geometry from u to v.
    provider : ElevationProvider or "auto"
        Elevation source (``"auto"``: IGN in France, Copernicus GLO-30 elsewhere).
    spacing : float
        Distance between two samples (m). 10 m suits 1-5 m models; 30 m is enough with Copernicus.
    smooth : float
        Length of the moving average applied to each profile (m): it removes the noise of the elevation model
        that would otherwise add spurious climbs. 0 disables it.
    flat : "auto", array of bool, column name or None
        Edges whose profile is a straight line between their ends. ``"auto"``: the ``bridge`` or ``tunnel``
        columns when present.
    profiles : DataFrame, optional
        Samples from :func:`edge_profiles` (to reuse a download).

    Returns
    -------
    GeoDataFrame
        A copy of *edges* with the terrain columns. Edges without any elevation get ``nan``.
    """
    if smooth < 0:
        raise ValueError("smooth must be >= 0")
    if profiles is None:
        profiles = edge_profiles(edges, provider=provider, spacing=spacing)
    if isinstance(flat, str) and flat == "auto":
        flat = np.zeros(len(edges), bool)
        for column in ("bridge", "tunnel"):
            if column in edges.columns:
                flat |= edges[column].eq(True).to_numpy()
    elif isinstance(flat, str):
        flat = edges[flat].eq(True).to_numpy()
    flat = np.zeros(len(edges), bool) if flat is None else np.asarray(flat, bool)
    if len(flat) != len(edges):
        raise ValueError("flat must have one value per edge")
    window = max(int(round(smooth / spacing)), 1) | 1  # odd window

    positions = profiles["position"].to_numpy()
    bounds = np.flatnonzero(np.diff(positions)) + 1
    samples = {position: (d, _fill(z, d)) for d, z, position in
               zip(np.split(profiles["distance"].to_numpy(), bounds), np.split(profiles["elevation"].to_numpy(), bounds),
                   positions[np.r_[0, bounds]] if len(positions) else [])}
    inside = _structure_nodes(edges, flat, samples) if flat.any() and {"u", "v"} <= set(edges.columns) else {}
    us = edges["u"].to_numpy() if inside else None
    vs = edges["v"].to_numpy() if inside else None

    result = np.full((len(edges), len(TERRAIN_COLUMNS)), np.nan)
    for position, (d, z) in samples.items():
        if np.isnan(z).any() or len(z) < 2:
            continue
        if flat[position]:
            z0, z1 = z[0], z[-1]
            if inside:
                z0, z1 = inside.get(us[position], z0), inside.get(vs[position], z1)
            z = np.interp(d, [d[0], d[-1]], [z0, z1])
        else:
            z = _smooth(z, window)
        dz = np.diff(z)
        length = d[-1] - d[0]
        # local grades between samples; the last (shorter) step is merged with the previous one
        dl, zl = d, z
        if len(d) > 2 and d[-1] - d[-2] < spacing / 2:
            dl, zl = np.delete(d, -2), np.delete(z, -2)
        steps = np.diff(dl)
        local = np.abs(np.diff(zl)[steps > 0] / steps[steps > 0])
        result[position] = (z[0], z[-1], dz[dz > 0].sum(), -dz[dz < 0].sum(),
                            (z[-1] - z[0]) / length if length > 0 else 0.0, local.max() if len(local) else 0.0)
    out = edges.copy()
    for i, column in enumerate(TERRAIN_COLUMNS):
        out[column] = result[:, i]
    missing = int(np.isnan(result[:, 0]).sum())
    if missing:
        logger.warning("%d edges have no elevation", missing)
    return out


def _structure_nodes(edges: gpd.GeoDataFrame, flat: np.ndarray, samples: dict) -> dict:
    """
    Elevation of the nodes inside bridges and tunnels.

    The ground model is only right where a structure meets ordinary edges (its anchors). Inside, a node gets
    the average of the anchor elevations weighted by the inverse of the distance along the structure, which is
    a linear interpolation along a simple bridge or tunnel.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra

    u, v = edges["u"].to_numpy(), edges["v"].to_numpy()
    ground = {}
    for position in np.flatnonzero(~flat):
        if position in samples:
            z = samples[position][1]
            for node, value in ((u[position], z[0]), (v[position], z[-1])):
                if np.isfinite(value):
                    ground.setdefault(node, []).append(value)
    ground = {node: float(np.mean(values)) for node, values in ground.items()}
    structure = np.flatnonzero(flat)
    nodes = pd.unique(np.concatenate([u[structure], v[structure]]))
    index = {node: i for i, node in enumerate(nodes)}
    anchors = np.array([index[node] for node in nodes if node in ground], dtype=int)
    if not len(anchors):
        return {}
    lengths = edges.geometry.length.to_numpy()[structure]
    rows, cols = [index[n] for n in u[structure]], [index[n] for n in v[structure]]
    graph = coo_matrix((np.maximum(lengths, 1e-3), (rows, cols)), shape=(len(nodes), len(nodes))).tocsr()
    distances = dijkstra(graph, directed=False, indices=anchors)  # anchors x structure nodes
    heights = np.array([ground[nodes[a]] for a in anchors])
    with np.errstate(divide="ignore"):
        weights = 1.0 / distances
    out = {}
    for j, node in enumerate(nodes):
        if node in ground:
            continue
        w = weights[:, j]
        reachable = np.isfinite(w) & (w > 0)
        if reachable.any():
            out[node] = float((w[reachable] * heights[reachable]).sum() / w[reachable].sum())
    return out


def node_elevations(edges: gpd.GeoDataFrame) -> pd.Series:
    """Elevation of every node, read from the ``ele_u`` / ``ele_v`` columns added by :func:`add_grades`."""
    if not {"ele_u", "ele_v"} <= set(edges.columns):
        raise KeyError("run add_grades first")
    values = pd.concat([pd.Series(edges["ele_u"].to_numpy(), index=edges["u"].to_numpy()),
                        pd.Series(edges["ele_v"].to_numpy(), index=edges["v"].to_numpy())])
    return values.groupby(level=0).mean().rename("elevation")


def oriented_terrain(edges: gpd.GeoDataFrame, forward) -> pd.DataFrame:
    """
    Terrain of edges as travelled: ``forward`` is True when an edge is travelled from u to v, False from v to u.

    Returns ``climb``, ``descent`` and ``grade`` in the direction of travel.
    """
    forward = np.broadcast_to(np.asarray(forward, bool), (len(edges),))
    climb, descent = edges["climb"].to_numpy(), edges["descent"].to_numpy()
    return pd.DataFrame({"climb": np.where(forward, climb, descent),
                         "descent": np.where(forward, descent, climb),
                         "grade": np.where(forward, 1.0, -1.0) * edges["grade"].to_numpy()}, index=edges.index)
