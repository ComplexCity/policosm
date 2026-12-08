import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString

from policosm.geoFunctions.elevation import FunctionProvider
from policosm.geoNetworks import trace_matching as matching_module
from policosm.geoNetworks.grades import add_grades
from policosm.geoNetworks.trace_matching import (edge_passages, match_segments, observed_speeds, speed_by_grade)

SLOPE = FunctionProvider(lambda x, y: 0.05 * x, crs=2154)


def segments_along(xs, y, speed, track, start=0.0, stops=()):
    """GPS segments moving along y between consecutive xs at a given speed; *stops* adds idle segments."""
    rows, t = [], start
    for a, b in zip(xs[:-1], xs[1:]):
        dt = abs(b - a) / speed
        rows.append((track, 0, t, dt, abs(b - a), speed, 90.0 if b > a else 270.0, LineString([(a, y), (b, y)])))
        t += dt
        if a in stops:
            rows.append((track, 0, t, 20.0, 0.5, 0.025, 0.0, LineString([(b, y), (b + 0.5, y)])))
            t += 20.0
    frame = pd.DataFrame(rows, columns=["track", "segment", "start", "dt", "distance", "speed", "bearing",
                                        "geometry"])
    frame["start"] = pd.Timestamp("2021-01-01", tz="UTC") + pd.to_timedelta(frame["start"], unit="s")
    return gpd.GeoDataFrame(frame, geometry="geometry", crs=2154)


@pytest.fixture
def street(make_edges):
    # main street along y = 0 and a parallel lane 30 m north going north-east
    return make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (200, 0)]),
                       (4, 5, [(0, 30), (200, 30)])])


def test_match_both_directions(street):
    east = segments_along([0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 200], 3.0, 5.0, "east")
    west = segments_along([200, 180, 160, 140, 120, 100], -4.0, 2.0, "west")
    matched = match_segments(pd.concat([east, west]), street)
    assert len(matched) == 15
    first = matched[matched.track == "east"]
    assert first["edge"].tolist() == [0] * 5 + [1] * 5 and first["forward"].all()
    assert (~matched[matched.track == "west"]["forward"]).all()
    np.testing.assert_allclose(first["offset"], 3.0)
    assert first["along"].iloc[0] == pytest.approx(10.0)


def test_heading_and_distance_filters(street):
    across = segments_along([0, 20], 3.0, 5.0, "across")
    across["bearing"] = 0.0  # heading north on an east-west street
    assert match_segments(across, street).empty
    far = segments_along([0, 20], 15.5, 5.0, "far")  # 15.5 m from y=0, 14.5 m from y=30
    assert match_segments(far, street)["edge"].tolist() == [2]
    assert match_segments(far, street, max_distance=10).empty
    with pytest.raises(ValueError):
        match_segments(far, street.to_crs(4326))
    with pytest.raises(ValueError):
        match_segments(far, street, max_angle=120)
    # input in another CRS is reprojected
    assert len(match_segments(segments_along([0, 20], 3.0, 5.0, "a").to_crs(4326), street)) == 1


def test_directed_arcs(make_edges):
    arcs = make_edges([(1, 2, [(0, 0), (100, 0)])])
    west = segments_along([80, 60, 40], 0.0, 2.0, "west")
    assert len(match_segments(west, arcs)) == 2
    assert match_segments(west, arcs, directed=True).empty


def test_stops_inherit_direction_and_count_in_passages(street):
    trip = segments_along([0, 20, 40, 60, 80, 100], 0.0, 5.0, "t", stops=(40,))
    matched = match_segments(trip, street)
    assert len(matched) == 6 and matched["forward"].all()
    passages = edge_passages(matched, street)
    assert len(passages) == 1
    row = passages.iloc[0]
    assert row["duration"] == pytest.approx(5 * 4 + 20) and row["distance"] == pytest.approx(100.5)
    assert row["speed"] == pytest.approx(100.5 / 40) and row["coverage"] == 1.0 and row["segments"] == 6


def test_passages_split_by_edge_and_filters(street):
    trip = segments_along([0, 20, 40, 60, 80, 100, 120, 140], 0.0, 5.0, "t")
    passages = edge_passages(match_segments(trip, street), street)
    assert passages["edge"].tolist() == [0, 1] and passages["distance"].tolist() == [100.0, 40.0]
    assert edge_passages(match_segments(trip, street), street, min_length=50)["edge"].tolist() == [0]
    assert len(edge_passages(match_segments(trip, street), street, min_coverage=0.5)) == 1
    empty = edge_passages(match_segments(trip, street).iloc[:0], street)
    assert empty.empty and "speed" in empty.columns


def test_observed_speeds_and_speed_by_grade(street):
    trips = [segments_along([0, 25, 50, 75, 100], 0.0, 3.0, f"up{i}") for i in range(6)]
    trips += [segments_along([100, 75, 50, 25, 0], 0.0, 6.0, f"down{i}") for i in range(6)]
    trips += [segments_along([0, 50, 100], 0.0, 8.0, "car")]
    passages = edge_passages(match_segments(pd.concat(trips, ignore_index=True), street), street)
    modes = pd.Series({**{f"up{i}": "bicycle" for i in range(6)}, **{f"down{i}": "bicycle" for i in range(6)}})
    table = observed_speeds(passages, modes)
    assert table.loc[(0, True, "bicycle"), "median_speed"] == pytest.approx(3.0)
    assert table.loc[(0, False, "bicycle"), "passages"] == 6
    assert table.loc[(0, True, "unknown"), "median_speed_kmh"] == pytest.approx(28.8)
    assert observed_speeds(passages, min_passages=7).index.get_level_values("mode").unique().tolist() == ["all"]

    graded = add_grades(street, provider=SLOPE, spacing=10, smooth=0)
    by_grade = speed_by_grade(passages, graded, modes=pd.DataFrame({"mode": modes}))
    bicycle = by_grade.loc["bicycle"]
    assert len(bicycle) == 2  # 5 % up and 5 % down
    up = bicycle[bicycle["mean_grade"] > 0].iloc[0]
    down = bicycle[bicycle["mean_grade"] < 0].iloc[0]
    assert up["mean_grade"] == pytest.approx(0.05) and up["median_speed"] == pytest.approx(3.0)
    assert down["median_speed"] == pytest.approx(6.0) and down["tracks"] == 6
    assert "unknown" not in by_grade.index.get_level_values("mode")  # one passage only
    with pytest.raises(KeyError):
        speed_by_grade(passages, street)


def test_module_exported():
    import policosm.geoNetworks as gn

    assert gn.trace_matching is matching_module
