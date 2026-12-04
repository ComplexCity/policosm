"""
LineString utilities: joining, cutting and asymmetric (tapered) buffers.

The asymmetric buffers come from the isochrone notebooks: an edge reached
with much time left gets a wide buffer at its start and a narrow one where
time runs out.

Created in March 2020 in ComplexCity Lab, @author: github.com/fpfaende
"""

from __future__ import annotations

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import substring, unary_union

__all__ = [
    "join_linestrings",
    "join_opposing_linestrings",
    "cut_linestring",
    "asymmetric_segment_buffer",
    "asymmetric_line_buffer",
]


def join_linestrings(linestrings: list) -> LineString | None:
    """
    Join successive LineStrings into one when each ends where the next starts.

    Returns ``None`` for an empty list or when two successive lines are not
    connected; the single element for a one-element list.
    """
    if len(linestrings) == 0:
        return None
    if len(linestrings) == 1:
        return linestrings[0]
    coords = list(linestrings[0].coords)
    for line in linestrings[1:]:
        current = list(line.coords)
        if coords[-1] != current[0]:
            return None
        coords.extend(current[1:])
    return LineString(coords)


def join_opposing_linestrings(linestrings: list) -> LineString | None:
    """
    Join successive LineStrings, reversing any line whose orientation is opposite.

    Each line may be given in either direction: the chain is followed from
    the first line and a line is reversed when it shares its last vertex with
    the end of the chain.  Returns ``None`` when the chain is broken.  The
    first line is reversed too when only its start touches the second line.
    """
    if len(linestrings) == 0:
        return None
    if len(linestrings) == 1:
        return linestrings[0]
    coords = list(linestrings[0].coords)
    second = list(linestrings[1].coords)
    if coords[-1] not in (second[0], second[-1]) and coords[0] in (second[0], second[-1]):
        coords.reverse()
    for line in linestrings[1:]:
        current = list(line.coords)
        if coords[-1] == current[0]:
            coords.extend(current[1:])
        elif coords[-1] == current[-1]:
            coords.extend(current[-2::-1])
        else:
            return None
    return LineString(coords)


def cut_linestring(line: LineString, distance: float) -> list[LineString]:
    """
    Cut *line* in two at *distance* (in CRS units) from its start.

    Returns ``[line]`` (a copy) when *distance* is outside ``(0, line.length)``,
    otherwise ``[before, after]`` where the cut point is shared by both parts.
    """
    if distance <= 0.0 or distance >= line.length:
        return [LineString(line)]
    return [substring(line, 0.0, distance), substring(line, distance, line.length)]


def asymmetric_segment_buffer(a: Point, b: Point, a_buffer: float, b_buffer: float) -> Polygon:
    """
    Tapered capsule around segment a–b: convex hull of a disc of radius
    *a_buffer* around *a* and of radius *b_buffer* around *b*.

    A radius of 0 uses the point itself.  When both radii are 0 the result
    is an empty Polygon (a segment has no area).
    """
    if a_buffer < 0 or b_buffer < 0:
        raise ValueError("buffer radii must be non-negative")
    parts = [a.buffer(a_buffer) if a_buffer > 0 else a, b.buffer(b_buffer) if b_buffer > 0 else b]
    hull = shapely.convex_hull(shapely.GeometryCollection(parts))
    return hull if isinstance(hull, Polygon) else Polygon()


def asymmetric_line_buffer(line: LineString, start_value: float, end_value: float) -> Polygon:
    """
    Buffer *line* with a radius interpolated linearly along its length from
    *start_value* at the first vertex to *end_value* at the last one.

    Runs in O(n) in the number of vertices.  Equal values fall back to a
    regular :meth:`LineString.buffer`.
    """
    if start_value < 0 or end_value < 0:
        raise ValueError("buffer radii must be non-negative")
    if start_value == end_value:
        return line.buffer(start_value) if start_value > 0 else Polygon()
    coords = np.asarray(line.coords, dtype=float)[:, :2]
    seg = np.hypot(np.diff(coords[:, 0]), np.diff(coords[:, 1]))
    cumulative = np.concatenate([[0.0], np.cumsum(seg)])
    total = cumulative[-1]
    if total == 0:
        return Point(coords[0]).buffer(max(start_value, end_value))
    radii = np.maximum(start_value + (end_value - start_value) * cumulative / total, 0.0)  # rounding below 0
    polygons = [
        asymmetric_segment_buffer(Point(coords[i]), Point(coords[i + 1]), float(radii[i]), float(radii[i + 1]))
        for i in range(len(coords) - 1)
        if seg[i] > 0
    ]
    return unary_union(polygons)
