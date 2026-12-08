"""
Random sampling of locations, e.g. origins inside a census zone (IRIS) for
multi-origin isochrones (ported from the ``low-carbon-mobility`` notebook).
"""

from __future__ import annotations

import numpy as np
import shapely
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry

__all__ = ["random_points_in_polygon"]


def random_points_in_polygon(polygon: BaseGeometry, n: int, seed: int | None = None,
                             max_iterations: int = 1000) -> list[Point]:
    """
    Uniformly sample *n* points inside *polygon* (Polygon or MultiPolygon).

    Vectorised rejection sampling in the bounding box.

    Parameters
    ----------
    polygon : Polygon or MultiPolygon
        Must have a positive area.
    n : int
        Number of points (>= 0).
    seed : int, optional
        Seed for reproducible sampling.
    max_iterations : int
        Safety bound on sampling rounds.

    Raises
    ------
    ValueError
        If *polygon* is empty or has no area, or *n* is negative.
    """
    if n < 0:
        raise ValueError("n must be >= 0")
    if polygon.is_empty or polygon.area <= 0:
        raise ValueError("polygon must have a positive area")
    rng = np.random.default_rng(seed)
    minx, miny, maxx, maxy = polygon.bounds
    fill = polygon.area / ((maxx - minx) * (maxy - miny))
    shapely.prepare(polygon)
    points: list[Point] = []
    for _ in range(max_iterations):
        if len(points) >= n:
            break
        batch = int((n - len(points)) / fill * 1.2) + 10
        xs = rng.uniform(minx, maxx, batch)
        ys = rng.uniform(miny, maxy, batch)
        candidates = shapely.points(xs, ys)
        inside = candidates[shapely.contains(polygon, candidates)]
        points.extend(inside[: n - len(points)].tolist())
    if len(points) < n:  # pragma: no cover - only for pathological shapes
        raise RuntimeError("could not sample enough points; increase max_iterations")
    return points
