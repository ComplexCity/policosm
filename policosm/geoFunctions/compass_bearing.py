"""
Compass bearings of segments and lines.

A compass bearing is measured clockwise from the north (0°) in degrees, in
[0, 360): east is 90°, south 180°, west 270°.  Coordinates must be planar
(projected CRS) for the bearings to be meaningful.

The circular statistics helpers are adapted from astropy
(https://docs.astropy.org/en/stable/_modules/astropy/stats/circstats.html).

Created in February 2019 in UTSEUS, @author: github.com/fpfaende
"""

from __future__ import annotations

import numpy as np
import shapely
from shapely.geometry import LineString

__all__ = [
    "compass_bearing",
    "compass_bearings",
    "circular_mean",
    "circular_variance",
    "line_bearing",
    "average_compass_bearing_line",
    "edge_bearings",
]


def compass_bearing(u: tuple, v: tuple) -> float:
    """
    Compass bearing of the segment going from point *u* to point *v*.

    Parameters
    ----------
    u, v : tuple of float
        ``(x, y)`` coordinates.

    Returns
    -------
    float
        Bearing in degrees in [0, 360), or ``nan`` when ``u == v``.
    """
    return float(compass_bearings(u[0], u[1], v[0], v[1]))


def compass_bearings(x1, y1, x2, y2) -> np.ndarray:
    """
    Vectorised compass bearings of segments ``(x1, y1) -> (x2, y2)``.

    Returns ``nan`` for zero-length segments.
    """
    dx = np.asarray(x2, dtype=float) - np.asarray(x1, dtype=float)
    dy = np.asarray(y2, dtype=float) - np.asarray(y1, dtype=float)
    bearing = (90.0 - np.degrees(np.arctan2(dy, dx))) % 360.0
    return np.where((dx == 0) & (dy == 0), np.nan, bearing)


def _components(data, p=1, phi=0.0, axis=None, weights=None):
    """Generalised rectangular components of circular data (radians)."""
    data = np.asarray(data, dtype=float)
    if weights is None:
        weights = np.ones((1,))
    try:
        weights = np.broadcast_to(np.asarray(weights, dtype=float), data.shape)
    except ValueError as error:
        raise ValueError("Weights and data have inconsistent shape.") from error
    total = np.sum(weights, axis)
    c = np.sum(weights * np.cos(p * (data - phi)), axis) / total
    s = np.sum(weights * np.sin(p * (data - phi)), axis) / total
    return c, s


def circular_mean(data, axis=None, weights=None):
    """
    Circular mean angle of directional data given in radians.

    Parameters
    ----------
    data : array-like
        Angles in radians.
    axis : int, optional
        Axis along which to compute; default flattens.
    weights : array-like, optional
        Weight of each angle (e.g. segment lengths).

    Returns
    -------
    float or numpy.ndarray
        Mean angle in (-pi, pi].

    References
    ----------
    S. R. Jammalamadaka, A. SenGupta. "Topics in Circular Statistics", 2001.
    """
    c, s = _components(data, 1, 0.0, axis, weights)
    return np.arctan2(s, c)


def circular_variance(data, axis=None, weights=None):
    """Circular variance ``1 - R`` in [0, 1] of angles given in radians (0 = all aligned)."""
    c, s = _components(data, 1, 0.0, axis, weights)
    return 1.0 - np.hypot(s, c)


def line_bearing(line: LineString) -> float:
    """Bearing of the straight line from the first to the last vertex of *line* (``nan`` if closed)."""
    (x1, y1), (x2, y2) = line.coords[0], line.coords[-1]
    return compass_bearing((x1, y1), (x2, y2))


def average_compass_bearing_line(line: LineString) -> float:
    """
    Length-weighted circular mean bearing of the segments of *line*.

    The length-weighted sum of the segment directions is the vector from the first to the last vertex, so this
    equals the bearing between the two extremities (``edge_bearings(method="endpoints")``, which is faster). It is
    kept for compatibility; for the orientation of curved streets, use the bearings of their segments.

    Parameters
    ----------
    line : LineString
        Line in a projected (metric) CRS.

    Returns
    -------
    float
        Bearing in degrees in [0, 360); ``nan`` for a zero-length line.
    """
    coords = np.asarray(line.coords, dtype=float)[:, :2]
    if len(coords) < 2:
        return float("nan")
    dx, dy = np.diff(coords[:, 0]), np.diff(coords[:, 1])
    lengths = np.hypot(dx, dy)
    keep = lengths > 0
    if not keep.any():
        return float("nan")
    bearings = compass_bearings(coords[:-1, 0], coords[:-1, 1], coords[1:, 0], coords[1:, 1])[keep]
    if len(bearings) == 1:
        return float(bearings[0])
    mean = np.degrees(circular_mean(np.radians(bearings), weights=lengths[keep])) % 360.0
    # round-off guard: values like 359.9999999999 or 1e-15 are reported as 0
    return 0.0 if np.isclose(mean, 360.0) or np.isclose(mean, 0.0, atol=1e-9) else float(mean)


def edge_bearings(edges, method: str = "endpoints") -> np.ndarray:
    """
    Bearing of every geometry of a GeoDataFrame / GeoSeries of lines.

    Parameters
    ----------
    edges : GeoDataFrame or GeoSeries
    method : {"endpoints", "average"}
        ``endpoints`` uses first and last vertices (fast, vectorised);
        ``average`` uses :func:`average_compass_bearing_line`.
    """
    geoms = edges.geometry.to_numpy() if hasattr(edges, "geometry") else np.asarray(edges)
    if method == "endpoints":
        first, last = shapely.get_point(geoms, 0), shapely.get_point(geoms, -1)
        return compass_bearings(shapely.get_x(first), shapely.get_y(first), shapely.get_x(last), shapely.get_y(last))
    if method == "average":
        return np.array([average_compass_bearing_line(g) for g in geoms], dtype=float)
    raise ValueError("method must be 'endpoints' or 'average'")
