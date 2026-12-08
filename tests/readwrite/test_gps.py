import numpy as np
import pandas as pd
import pytest
from pyproj import Transformer

from policosm.readwrite import gps as gps_module
from policosm.readwrite.gps import _tiles, classify_tracks, fetch_osm_trackpoints, parse_gpx, trace_segments

GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.0" creator="OpenStreetMap.org" xmlns="http://www.topografix.com/GPX/1/0">
  <trk>
    <name>morning ride</name>
    <desc>to work</desc>
    <url>https://api.openstreetmap.org/user/someone/traces/1</url>
    <trkseg>
      <trkpt lat="45.7600000" lon="4.8300000"><ele>170</ele><time>2020-05-01T08:00:00Z</time></trkpt>
      <trkpt lat="45.7601000" lon="4.8300000"><time>2020-05-01T08:00:05Z</time></trkpt>
    </trkseg>
    <trkseg>
      <trkpt lat="45.7700000" lon="4.8400000"><time>2020-05-01T09:00:00Z</time></trkpt>
    </trkseg>
  </trk>
  <trk>
    <trkseg>
      <trkpt lat="45.7500000" lon="4.8200000"/>
    </trkseg>
  </trk>
</gpx>
"""


def test_parse_gpx(tmp_path):
    points = parse_gpx(GPX)
    assert list(points.columns) == ["track", "segment", "lon", "lat", "time", "ele"]
    assert points["track"].tolist() == ["0", "0", "0", "1"] and points["segment"].tolist() == [0, 0, 1, 0]
    assert points["time"].iloc[1] == pd.Timestamp("2020-05-01T08:00:05Z")
    assert points["time"].isna().tolist() == [False, False, False, True]
    assert points["ele"].iloc[0] == 170.0 and np.isnan(points["ele"].iloc[1])
    meta = parse_gpx(GPX, keep_metadata=True, track_prefix="x/")
    assert meta["track"].iloc[0] == "x/0" and meta["name"].iloc[0] == "morning ride"
    assert meta["url"].iloc[0].endswith("/traces/1") and pd.isna(meta["name"].iloc[3])
    path = tmp_path / "ride.gpx"
    path.write_text(GPX)
    assert len(parse_gpx(path)) == len(parse_gpx(str(path))) == 4
    assert len(parse_gpx(GPX.encode())) == 4
    v11 = GPX.replace("GPX/1/0", "GPX/1/1").replace('version="1.0"', 'version="1.1"')
    assert len(parse_gpx(v11)) == 4


def test_tiles():
    assert _tiles((4.8, 45.7, 4.9, 45.8), 0.25) == [(4.8, 45.7, 4.9, 45.8)]
    tiles = _tiles((4.5, 45.5, 5.0, 45.75), 0.25)
    assert len(tiles) == 2 and tiles[0][2] == pytest.approx(4.75)
    with pytest.raises(ValueError):
        _tiles((5.0, 45.0, 4.0, 46.0), 0.25)
    with pytest.raises(ValueError):
        _tiles((500000, 6000000, 510000, 6010000), 0.25)


def test_fetch_pages_tiles_and_cache(monkeypatch, tmp_path):
    calls = []

    def fake_get(url, user_agent, timeout):
        calls.append(url)
        page = int(url.rsplit("page=", 1)[1])
        return GPX.encode() if page == 0 else GPX.replace("<trk>", "<trk>", 1).split("<trk>")[0].encode() + \
            b"<trk><trkseg></trkseg></trk></gpx>"

    monkeypatch.setattr(gps_module, "_get", fake_get)
    monkeypatch.setattr(gps_module, "POINTS_PER_PAGE", 4)  # page 0 is "full": ask page 1
    points = fetch_osm_trackpoints((4.5, 45.5, 5.0, 45.75), cache_dir=tmp_path, pause=0)
    assert len(calls) == 4  # 2 tiles x 2 pages
    assert len(points) == 2 * 3  # timed points only
    assert points["track"].nunique() == 2 and "name" not in points.columns
    assert points["track"].iloc[0].endswith("/0/0")
    # second call: everything comes from the cache
    again = fetch_osm_trackpoints((4.5, 45.5, 5.0, 45.75), cache_dir=tmp_path, pause=0)
    assert len(calls) == 4 and again.equals(points)
    every = fetch_osm_trackpoints((4.5, 45.5, 4.6, 45.6), max_pages=1, timed_only=False, keep_metadata=True,
                                  pause=0)
    assert len(every) == 4 and "url" in every.columns and len(calls) == 5
    with pytest.raises(ValueError):
        fetch_osm_trackpoints((4.5, 45.5, 4.6, 45.6), max_pages=0)


def _track(xy_t, track="a", crs=2154):
    """Points from (x, y, seconds) in Lambert-93."""
    to_lonlat = Transformer.from_crs(crs, 4326, always_xy=True)
    x, y, t = np.array(xy_t, float).T
    lon, lat = to_lonlat.transform(x, y)
    return pd.DataFrame({"track": track, "segment": 0, "lon": lon, "lat": lat,
                         "time": pd.Timestamp("2021-01-01", tz="UTC") + pd.to_timedelta(t, unit="s")})


def test_trace_segments():
    points = pd.concat([
        _track([(0, 0, 0), (10, 0, 2), (20, 0, 4), (20, 0, 4.1), (30, 0, 100), (40, 0, 102), (2000, 0, 103)]),
        _track([(0, 0, 0), (0, 5, 5)], track="b"),
    ])
    segments = trace_segments(points, crs=2154)
    assert segments.crs.to_epsg() == 2154
    a = segments[segments.track == "a"]
    # duplicates (0.1 s), the 96 s gap and the 1960 m jump are dropped
    np.testing.assert_allclose(a["speed"], [5.0, 5.0, 5.0], atol=1e-3)
    np.testing.assert_allclose(a["bearing"], 90.0, atol=0.1)
    north = segments[segments.track == "b"]["bearing"].iloc[0]
    assert 0 <= north < 360
    assert min(north, 360 - north) <= 0.1
    assert a.geometry.length.round(3).tolist() == [10.0, 10.0, 10.0]
    auto = trace_segments(points)  # most accurate CRS for Lyon
    assert auto.crs.is_projected and len(auto) == len(segments)
    with pytest.raises(KeyError):
        trace_segments(points.drop(columns="time"))


def test_classify_tracks():
    segments = pd.DataFrame({"track": ["w"] * 3 + ["b"] * 3 + ["c"] * 3 + ["s"],
                             "dt": [30.0] * 9 + [5.0],
                             "speed": [1.2, 1.4, 0.1, 4.0, 5.5, 6.0, 12.0, 14.0, 3.0, 1.0]})
    segments["distance"] = segments["dt"] * segments["speed"]
    tracks = classify_tracks(segments)
    assert tracks["mode"].to_dict() == {"b": "bicycle", "c": "motorised", "s": "unknown", "w": "foot"}
    assert tracks.loc["w", "duration"] == 60.0  # the stop is not moving time
    assert classify_tracks(segments, min_duration_s=0).loc["s", "mode"] == "foot"
    with pytest.raises(ValueError):
        classify_tracks(segments, limits={"foot": 5, "bicycle": 2})


def test_module_exported():
    import policosm.readwrite as rw

    assert rw.gps is gps_module and rw.parse_gpx is parse_gpx
