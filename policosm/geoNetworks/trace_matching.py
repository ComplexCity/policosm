"""
Match GPS segments to network edges and measure speeds on the network.

1. :func:`match_segments` assigns each GPS segment (see :func:`policosm.readwrite.gps.trace_segments`) to the
   nearest edge whose direction agrees with the movement;
2. :func:`edge_passages` merges the consecutive segments of a track on the same edge into one passage, with its
   duration (stops included) and speed;
3. :func:`observed_speeds` summarises passages per edge and direction, and :func:`speed_by_grade` per grade
   class (edges need the terrain columns of :func:`policosm.geoNetworks.grades.add_grades`).

The matching is local (nearest edge with a heading check), not a full map-matching: it is robust enough to
measure speeds on streets but can mismatch at junctions and on parallel ways closer than the GPS error.
"""

from __future__ import annotations

from typing import Sequence

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from policosm.geoNetworks.grades import oriented_terrain

GRADE_BINS = (-np.inf, -0.08, -0.05, -0.03, -0.01, 0.01, 0.03, 0.05, 0.08, np.inf)


def _angle(a, b):
    """Absolute difference between two bearings (degrees, 0-180)."""
    return np.abs((np.asarray(a) - np.asarray(b) + 180.0) % 360.0 - 180.0)


def _edge_bearing_at(lines: np.ndarray, positions: np.ndarray, step: float = 2.0) -> np.ndarray:
    lengths = shapely.length(lines)
    before = shapely.line_interpolate_point(lines, np.clip(positions - step, 0, lengths))
    after = shapely.line_interpolate_point(lines, np.clip(positions + step, 0, lengths))
    dx = shapely.get_x(after) - shapely.get_x(before)
    dy = shapely.get_y(after) - shapely.get_y(before)
    return np.degrees(np.arctan2(dx, dy)) % 360


def match_segments(segments: gpd.GeoDataFrame, edges: gpd.GeoDataFrame, max_distance: float = 15.0,
                   max_angle: float = 35.0, directed: bool = False, min_move: float = 2.0) -> gpd.GeoDataFrame:
    """
    Assign each GPS segment to an edge.

    Parameters
    ----------
    segments : GeoDataFrame
        From :func:`policosm.readwrite.gps.trace_segments` (``track, segment, start, dt, distance, speed,
        bearing``).
    edges : GeoDataFrame
        Network edges (projected CRS, geometry from u to v).
    max_distance : float
        Largest distance (m) between the middle of a segment and its edge.
    max_angle : float
        Largest difference (degrees) between the heading of the segment and the direction of the edge.
    directed : bool
        Edges are arcs (one row per direction): only travel from u to v is accepted. Otherwise an edge can be
        travelled both ways and ``forward`` tells which.
    min_move : float
        Segments shorter than this (m), e.g. waiting at a light, have no reliable heading: they are matched to
        the nearest edge and take the direction of the previous segment of the track when it is on the same
        edge.

    Returns
    -------
    GeoDataFrame
        The matched segments with ``edge`` (index label of the edge), ``forward`` (bool), ``offset`` (distance
        to the edge, m) and ``along`` (position of the segment middle along the edge, m from u). Segments
        without a matching edge are dropped.
    """
    if edges.crs is None or not edges.crs.is_projected:
        raise ValueError("edges need a projected CRS in metres")
    if max_distance <= 0 or not 0 < max_angle <= 90:
        raise ValueError("max_distance must be positive and max_angle in (0, 90]")
    segs = segments.to_crs(edges.crs) if segments.crs != edges.crs else segments
    segs = segs.sort_values(["track", "segment", "start"], kind="stable")
    middles = shapely.line_interpolate_point(segs.geometry.to_numpy(), 0.5, normalized=True)
    seg_i, edge_j = edges.sindex.query(middles, predicate="dwithin", distance=max_distance)
    lines = edges.geometry.to_numpy()[edge_j]
    offset = shapely.distance(middles[seg_i], lines)
    along = shapely.line_locate_point(lines, middles[seg_i])
    angle = _angle(segs["bearing"].to_numpy()[seg_i], _edge_bearing_at(lines, along))
    moving = segs["distance"].to_numpy()[seg_i] >= min_move
    forward = angle <= max_angle
    backward = (180.0 - angle) <= max_angle
    ok = ~moving | forward | (backward & (not directed))
    heading = np.where(forward, angle, 180.0 - angle)
    # cost: offset, plus the heading disagreement expressed in metres (1 m per 3 degrees)
    cost = offset + np.where(moving, heading / 3.0, 0.0)
    candidates = pd.DataFrame({"seg": seg_i, "edge": edge_j, "cost": cost, "offset": offset, "along": along,
                               "forward": np.where(moving, forward, np.nan)})[ok]
    if directed:
        candidates.loc[candidates["forward"].isna(), "forward"] = 1.0
    best = candidates.sort_values(["seg", "cost"], kind="stable").drop_duplicates("seg")
    out = segs.iloc[best["seg"].to_numpy()].copy()
    out["edge"] = edges.index.to_numpy()[best["edge"].to_numpy()]
    out["offset"] = best["offset"].to_numpy()
    out["along"] = best["along"].to_numpy()
    forward = pd.Series(best["forward"].to_numpy(), index=out.index)
    # stationary segments inherit the direction of the previous segment of their track on the same edge
    run = ((out["track"] != out["track"].shift()) | (out["segment"] != out["segment"].shift())
           | (out["edge"] != out["edge"].shift())).cumsum()
    forward = forward.groupby(run).ffill().groupby(run).bfill()
    out["forward"] = forward
    out = out[out["forward"].notna()].copy()
    out["forward"] = out["forward"].astype(bool)
    return out


def edge_passages(matched: gpd.GeoDataFrame, edges: gpd.GeoDataFrame, min_length: float = 30.0,
                  min_coverage: float = 0.0) -> pd.DataFrame:
    """
    Merge consecutive matched segments of a track on the same edge and direction into passages.

    Parameters
    ----------
    matched : GeoDataFrame
        From :func:`match_segments`.
    edges : GeoDataFrame
        The edges used for the matching.
    min_length : float
        Shorter passages (m travelled) are dropped: their speed is dominated by GPS noise.
    min_coverage : float
        Minimum share of the edge length travelled (0-1).

    Returns
    -------
    DataFrame
        ``track, edge, forward, start, duration (s), distance (m), speed (m/s), coverage, segments``.
    """
    if matched.empty:
        return pd.DataFrame(columns=["track", "edge", "forward", "start", "duration", "distance", "speed",
                                     "coverage", "segments"])
    m = matched.sort_values(["track", "segment", "start"], kind="stable")
    run = ((m["track"] != m["track"].shift()) | (m["segment"] != m["segment"].shift())
           | (m["edge"] != m["edge"].shift()) | (m["forward"] != m["forward"].shift())).cumsum()
    grouped = m.groupby(run)
    passages = pd.DataFrame({"track": grouped["track"].first(), "edge": grouped["edge"].first(),
                             "forward": grouped["forward"].first(), "start": grouped["start"].first(),
                             "duration": grouped["dt"].sum(), "distance": grouped["distance"].sum(),
                             "segments": grouped.size()}).reset_index(drop=True)
    passages["speed"] = passages["distance"] / passages["duration"]
    lengths = edges.geometry.length
    passages["coverage"] = (passages["distance"] / lengths.reindex(passages["edge"]).to_numpy()).clip(upper=1.0)
    keep = (passages["distance"] >= min_length) & (passages["coverage"] >= min_coverage)
    columns = ["track", "edge", "forward", "start", "duration", "distance", "speed", "coverage", "segments"]
    return passages.loc[keep, columns].reset_index(drop=True)


def _attach_modes(passages: pd.DataFrame, modes) -> pd.Series:
    if modes is None:
        return pd.Series("all", index=passages.index)
    if isinstance(modes, pd.DataFrame):
        modes = modes["mode"]
    return passages["track"].map(modes).fillna("unknown")


def observed_speeds(passages: pd.DataFrame, modes=None, min_passages: int = 1) -> pd.DataFrame:
    """
    Speeds per edge, direction and mode: ``passages``, ``median_speed``, ``mean_speed`` (distance-weighted,
    m/s) and ``median_speed_kmh``.

    *modes* maps tracks to modes (a Series or the DataFrame of
    :func:`policosm.readwrite.gps.classify_tracks`); without it every passage is mode ``all``.
    """
    data = passages.assign(mode=_attach_modes(passages, modes))
    grouped = data.groupby(["edge", "forward", "mode"])
    table = pd.DataFrame({"passages": grouped.size(), "median_speed": grouped["speed"].median(),
                          "mean_speed": grouped["distance"].sum() / grouped["duration"].sum()})
    table["median_speed_kmh"] = table["median_speed"] * 3.6
    return table[table["passages"] >= min_passages]


def speed_by_grade(passages: pd.DataFrame, edges: gpd.GeoDataFrame, modes=None,
                   bins: Sequence[float] = GRADE_BINS, min_passages: int = 5) -> pd.DataFrame:
    """
    Speed as a function of the grade in the direction of travel.

    Parameters
    ----------
    passages : DataFrame
        From :func:`edge_passages`.
    edges : GeoDataFrame
        With the terrain columns of :func:`policosm.geoNetworks.grades.add_grades`.
    modes : Series or DataFrame, optional
        Mode of each track (see :func:`observed_speeds`).
    bins : sequence of float
        Grade class limits (0.05 = 5 % uphill, -0.05 = 5 % downhill).
    min_passages : int
        Classes with fewer passages are dropped.

    Returns
    -------
    DataFrame indexed by mode and grade class: ``passages``, ``tracks``, ``mean_grade``, ``q25``,
    ``median_speed``, ``q75`` (m/s) and ``median_speed_kmh``.
    """
    if "grade" not in edges.columns:
        raise KeyError("edges need a grade column: run policosm.geoNetworks.grades.add_grades first")
    terrain = oriented_terrain(edges.loc[passages["edge"]], passages["forward"].to_numpy())
    data = passages.assign(mode=_attach_modes(passages, modes).to_numpy(), grade=terrain["grade"].to_numpy())
    data = data[data["grade"].notna()]
    data["grade_class"] = pd.cut(data["grade"], bins=list(bins))
    grouped = data.groupby(["mode", "grade_class"], observed=True)
    table = pd.DataFrame({"passages": grouped.size(), "tracks": grouped["track"].nunique(),
                          "mean_grade": grouped["grade"].mean(), "q25": grouped["speed"].quantile(0.25),
                          "median_speed": grouped["speed"].median(), "q75": grouped["speed"].quantile(0.75)})
    table["median_speed_kmh"] = table["median_speed"] * 3.6
    return table[table["passages"] >= min_passages]
