"""
GPS traces: read GPX files, download the public GPS traces of OpenStreetMap, and turn points into timed
segments with speeds.

The OpenStreetMap API serves every public GPS point uploaded by contributors
(``/api/0.6/trackpoints``, at most 0.25° × 0.25° per request, 5000 points per page). Points of
"identifiable" and "trackable" traces come with timestamps, which is what speed studies need. The name,
description and user link of a trace are dropped unless ``keep_metadata=True``: a trace is personal data
and analyses should only keep the speeds.

    >>> points = fetch_osm_trackpoints((4.82, 45.76, 4.84, 45.78), cache_dir="gps-cache")
    >>> segments = trace_segments(points)
    >>> tracks = classify_tracks(segments)
"""

from __future__ import annotations

import hashlib
import logging
import math
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import Sequence

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

logger = logging.getLogger(__name__)

OSM_TRACKPOINTS_URL = "https://api.openstreetmap.org/api/0.6/trackpoints"
USER_AGENT = "policosm"
MAX_TILE_DEGREES = 0.25
POINTS_PER_PAGE = 5000

# speed thresholds (m/s) used by classify_tracks, on the 85th percentile of the moving speeds of a track
MODE_SPEED_LIMITS = {"foot": 2.5, "bicycle": 9.0}

POINT_COLUMNS = ["track", "segment", "lon", "lat", "time", "ele"]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_gpx(source, keep_metadata: bool = False, track_prefix: str = "") -> pd.DataFrame:
    """
    Read the track points of a GPX document (1.0 or 1.1).

    Parameters
    ----------
    source : str, bytes or path
        GPX text or a path to a ``.gpx`` file.
    keep_metadata : bool
        Keep the ``name``, ``desc`` and ``url`` of each track.
    track_prefix : str
        Prefix of the track identifiers (to keep them unique across files).

    Returns
    -------
    DataFrame
        ``track, segment, lon, lat, time (UTC, NaT if absent), ele (nan if absent)`` in document order.
    """
    if isinstance(source, Path) or (isinstance(source, str) and not source.lstrip().startswith("<")):
        source = Path(source).read_bytes()
    root = ElementTree.fromstring(source)
    rows, meta = [], {}
    for t, track in enumerate(element for element in root if _local(element.tag) == "trk"):
        track_id = f"{track_prefix}{t}"
        info = {}
        for s, segment in enumerate(element for element in track if _local(element.tag) == "trkseg"):
            for point in segment:
                if _local(point.tag) != "trkpt":
                    continue
                values = {_local(child.tag): child.text for child in point}
                rows.append((track_id, s, float(point.get("lon")), float(point.get("lat")), values.get("time"),
                             values.get("ele")))
        if keep_metadata:
            for child in track:
                name = _local(child.tag)
                if name in ("name", "desc", "url"):
                    info[name] = (child.text or "").strip()
            meta[track_id] = info
    points = pd.DataFrame(rows, columns=POINT_COLUMNS)
    points["time"] = pd.to_datetime(points["time"], utc=True, errors="coerce", format="ISO8601")
    points["ele"] = pd.to_numeric(points["ele"], errors="coerce")
    if keep_metadata:
        info = pd.DataFrame.from_dict(meta, orient="index").reindex(columns=["name", "desc", "url"])
        points = points.join(info, on="track")
    return points


def _tiles(bbox: Sequence[float], size: float) -> list[tuple[float, float, float, float]]:
    west, south, east, north = map(float, bbox)
    if not (west < east and south < north):
        raise ValueError("bbox must be (west, south, east, north) with west < east and south < north")
    if not (-180 <= west and east <= 180 and -90 <= south and north <= 90):
        raise ValueError("bbox must be in degrees")
    nx, ny = math.ceil((east - west) / size - 1e-9), math.ceil((north - south) / size - 1e-9)
    xs, ys = np.linspace(west, east, nx + 1), np.linspace(south, north, ny + 1)
    return [(xs[i], ys[j], xs[i + 1], ys[j + 1]) for j in range(ny) for i in range(nx)]


def _get(url: str, user_agent: str, timeout: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def fetch_osm_trackpoints(bbox: Sequence[float], max_pages: int | None = None, cache_dir=None,
                          user_agent: str = USER_AGENT, pause: float = 1.0, timeout: float = 120.0,
                          timed_only: bool = True, keep_metadata: bool = False,
                          url: str = OSM_TRACKPOINTS_URL) -> pd.DataFrame:
    """
    Download the public GPS points of OpenStreetMap inside a bounding box.

    Parameters
    ----------
    bbox : (west, south, east, north)
        In degrees. Boxes larger than 0.25° are split into tiles.
    max_pages : int, optional
        Pages of 5000 points per tile (all pages when None). Dense city centres have hundreds of pages.
    cache_dir : path, optional
        Store every page there and read it back on the next call (recommended: be gentle with the API).
    user_agent : str
        Identifies the software (not the user).
    pause : float
        Seconds between two requests.
    timed_only : bool
        Keep only points with a timestamp (the only ones usable for speeds).
    keep_metadata : bool
        Keep trace names, descriptions and user links (personal data: off by default).

    Returns
    -------
    DataFrame
        One row per point (see :func:`parse_gpx`), with a ``track`` id unique across pages and tiles. A trace
        cut by a page or tile border becomes several tracks.
    """
    if max_pages is not None and max_pages < 1:
        raise ValueError("max_pages must be >= 1")
    cache = Path(cache_dir) if cache_dir is not None else None
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
    frames = []
    for tile in _tiles(bbox, MAX_TILE_DEGREES):
        box = ",".join(f"{v:.7f}" for v in tile)
        page = 0
        while max_pages is None or page < max_pages:
            query = urllib.parse.urlencode({"bbox": box, "page": page})
            key = hashlib.sha1(f"{url}?{query}".encode()).hexdigest()[:20]
            path = cache / f"trackpoints-{key}.gpx" if cache is not None else None
            if path is not None and path.exists():
                data = path.read_bytes()
            else:
                data = _get(f"{url}?{query}", user_agent, timeout)
                if path is not None:
                    path.write_bytes(data)
                time.sleep(pause)
            points = parse_gpx(data, keep_metadata=keep_metadata, track_prefix=f"{box}/{page}/")
            logger.info("tile %s page %d: %d points", box, page, len(points))
            frames.append(points)
            if len(points) < POINTS_PER_PAGE:
                break
            page += 1
    columns = POINT_COLUMNS + (["name", "desc", "url"] if keep_metadata else [])
    frames = [frame for frame in frames if len(frame)]
    points = pd.concat(frames, ignore_index=True) if frames else parse_gpx(b"<gpx/>", keep_metadata=keep_metadata)
    points = points.reindex(columns=columns)
    if timed_only:
        points = points[points["time"].notna()].reset_index(drop=True)
    return points


def trace_segments(points: pd.DataFrame, crs=None, max_gap_s: float = 30.0, max_speed_m_s: float = 50.0,
                   min_dt_s: float = 0.5) -> gpd.GeoDataFrame:
    """
    Consecutive timed points of each track segment become straight segments with a speed.

    Parameters
    ----------
    points : DataFrame
        ``track, segment, lon, lat, time`` (as returned by :func:`parse_gpx`).
    crs : optional
        Metric CRS of the result (default: the most accurate one for the area, see
        :func:`policosm.utils.projections.get_most_accurate_epsg`).
    max_gap_s : float
        Longer gaps between two points split the trace (signal loss, pauses).
    max_speed_m_s : float
        Faster segments are GPS jumps and are dropped.
    min_dt_s : float
        Shorter time steps are duplicates and are dropped.

    Returns
    -------
    GeoDataFrame
        ``track, segment, start, dt, distance, speed`` (m/s), ``bearing`` (degrees from north) and a 2-point
        LineString.
    """
    required = {"track", "segment", "lon", "lat", "time"}
    if not required <= set(points.columns):
        raise KeyError(f"points need the columns {sorted(required)}")
    data = points[points["time"].notna()].sort_values(["track", "segment", "time"], kind="stable")
    if crs is None:
        from policosm.utils.projections import get_most_accurate_epsg

        crs = get_most_accurate_epsg((data["lon"].mean(), data["lat"].mean())) if len(data) else 3857
    geometry = gpd.GeoSeries(gpd.points_from_xy(data["lon"], data["lat"]), crs=4326).to_crs(crs)
    x, y = geometry.x.to_numpy(), geometry.y.to_numpy()
    t = (data["time"] - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds().to_numpy()
    same = (data["track"].to_numpy()[1:] == data["track"].to_numpy()[:-1]) & \
           (data["segment"].to_numpy()[1:] == data["segment"].to_numpy()[:-1])
    dt = np.diff(t)
    distance = np.hypot(np.diff(x), np.diff(y))
    with np.errstate(divide="ignore", invalid="ignore"):
        speed = distance / dt
    keep = same & (dt >= min_dt_s) & (dt <= max_gap_s) & (speed <= max_speed_m_s)
    i = np.flatnonzero(keep)
    bearing = np.degrees(np.arctan2(x[i + 1] - x[i], y[i + 1] - y[i])) % 360
    lines = shapely.linestrings(np.stack([np.column_stack([x[i], y[i]]), np.column_stack([x[i + 1], y[i + 1]])],
                                         axis=1))
    return gpd.GeoDataFrame({"track": data["track"].to_numpy()[i], "segment": data["segment"].to_numpy()[i],
                             "start": data["time"].to_numpy()[i], "dt": dt[i], "distance": distance[i],
                             "speed": speed[i], "bearing": bearing}, geometry=lines, crs=crs)


def classify_tracks(segments: pd.DataFrame, limits: dict | None = None, moving_speed: float = 0.5,
                    min_duration_s: float = 60.0, quantile: float = 0.85) -> pd.DataFrame:
    """
    Guess the travel mode of each track from its speeds.

    The ``quantile`` of the moving speeds (above ``moving_speed``) is compared to ``limits``
    (default :data:`MODE_SPEED_LIMITS`: foot below 2.5 m/s = 9 km/h, bicycle below 9 m/s = 32 km/h, motorised
    above). Tracks shorter than ``min_duration_s`` are ``unknown``. Speed alone cannot separate a fast cyclist
    from a car in traffic: treat the labels as a first filter.

    Returns
    -------
    DataFrame indexed by track: ``duration`` (s), ``distance`` (m), ``median_speed``, ``speed_q`` (m/s),
    ``mode``.
    """
    limits = dict(MODE_SPEED_LIMITS if limits is None else limits)
    if set(limits) != {"foot", "bicycle"} or not 0 < limits["foot"] < limits["bicycle"]:
        raise ValueError("limits must be {'foot': a, 'bicycle': b} with 0 < a < b")
    moving = segments[segments["speed"] > moving_speed]
    grouped = moving.groupby("track")
    tracks = pd.DataFrame({"duration": grouped["dt"].sum(), "distance": grouped["distance"].sum(),
                           "median_speed": grouped["speed"].median(),
                           "speed_q": grouped["speed"].quantile(quantile)})
    mode = np.where(tracks["speed_q"] < limits["foot"], "foot",
                    np.where(tracks["speed_q"] < limits["bicycle"], "bicycle", "motorised"))
    tracks["mode"] = np.where(tracks["duration"] < min_duration_s, "unknown", mode)
    return tracks
