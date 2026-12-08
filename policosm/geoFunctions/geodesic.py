"""
Geodesic helpers on the ellipsoid (no projection distortion).

Ported from the ``china-100km-circle`` notebook, which used geographiclib
with the CGCS2000 ellipsoid; :class:`pyproj.Geod` gives the same results
without the extra dependency.
"""

from __future__ import annotations

import numpy as np
from pyproj import Geod
from shapely.geometry import Polygon

__all__ = ["geodesic_buffer", "geodesic_distance", "ELLIPSOIDS"]

#: Ellipsoids by name: (semi-major axis in m, inverse flattening).
ELLIPSOIDS = {
    "WGS84": (6378137.0, 298.257223563),
    "GRS80": (6378137.0, 298.257222101),
    "CGCS2000": (6378137.0, 298.257222101),  # EPSG:4479/4490, as in the notebook
}


def _geod(ellipsoid: str) -> Geod:
    if ellipsoid not in ELLIPSOIDS:
        raise ValueError(f"unknown ellipsoid {ellipsoid!r}; choose among {sorted(ELLIPSOIDS)}")
    a, rf = ELLIPSOIDS[ellipsoid]
    return Geod(a=a, rf=rf)


def geodesic_buffer(lon: float, lat: float, distance: float, n_points: int = 360,
                    ellipsoid: str = "WGS84") -> Polygon:
    """
    Geodesic circle of radius *distance* metres around ``(lon, lat)``.

    Parameters
    ----------
    lon, lat : float
        Centre in degrees (EPSG:4326 order).
    distance : float
        Radius in metres (> 0).
    n_points : int
        Number of vertices (>= 3).
    ellipsoid : str
        One of :data:`ELLIPSOIDS`.

    Returns
    -------
    Polygon
        In longitude/latitude.

    Raises
    ------
    ValueError
        For invalid arguments, or when the circle contains a pole or crosses
        the antimeridian (a lon/lat polygon cannot represent it).
    """
    if distance <= 0:
        raise ValueError("distance must be > 0")
    if n_points < 3:
        raise ValueError("n_points must be >= 3")
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError("lon must be in [-180, 180] and lat in [-90, 90]")
    geod = _geod(ellipsoid)
    azimuths = np.linspace(0.0, 360.0, n_points, endpoint=False)
    lons, lats, _ = geod.fwd(np.full(n_points, lon), np.full(n_points, lat), azimuths, np.full(n_points, distance))
    lons = np.asarray(lons)
    if np.any(np.abs(np.diff(np.append(lons, lons[0]))) > 180.0):
        raise ValueError("the circle crosses the antimeridian or contains a pole")
    return Polygon(zip(lons, lats))


def geodesic_distance(lon1, lat1, lon2, lat2, ellipsoid: str = "WGS84"):
    """Geodesic distance in metres between points (scalars or arrays, degrees)."""
    _, _, dist = _geod(ellipsoid).inv(lon1, lat1, lon2, lat2)
    return dist
