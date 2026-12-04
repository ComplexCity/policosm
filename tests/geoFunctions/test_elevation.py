import io

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, Point

from policosm.geoFunctions import elevation as elevation_module
from policosm.geoFunctions.elevation import (ChainProvider, CopernicusProvider, FunctionProvider, IGNAltiProvider,
                                             RasterProvider, _bilinear, copernicus_tile, default_provider,
                                             elevation_at)

PLANE = FunctionProvider(lambda x, y: 100 + 0.05 * x + 0.01 * y, crs=2154, name="plane")


def test_function_provider_with_arrays_and_geoseries():
    z = elevation_at([(0, 0), (100, 0), (0, 100)], provider=PLANE, crs=2154)
    assert z.tolist() == [100.0, 105.0, 101.0] and z.name == "elevation"
    points = gpd.GeoSeries([Point(200, 0), Point(0, 0)], index=["a", "b"], crs=2154)
    z = elevation_at(points, provider=PLANE)
    assert z.to_dict() == {"a": 110.0, "b": 100.0}
    # other CRS: points are reprojected to the provider CRS
    z = elevation_at(points.to_crs(4326), provider=PLANE)
    np.testing.assert_allclose(z, [110.0, 100.0], atol=1e-3)
    # polygons use a point inside them, GeoDataFrames work too
    frame = gpd.GeoDataFrame(geometry=[Point(100, 0).buffer(1)], crs=2154)
    assert elevation_at(frame, provider=PLANE).iloc[0] == pytest.approx(105.0, abs=0.1)


def test_each_location_is_asked_once():
    calls = []
    counter = FunctionProvider(lambda x, y: calls.append(len(x)) or x * 0, crs=2154)
    z = elevation_at([(0, 0), (0, 0), (0.001, 0), (5, 5)], provider=counter, crs=2154)
    assert len(z) == 4 and calls == [2]
    elevation_at([(0, 0), (0, 0)], provider=counter, crs=2154, decimals=None)
    assert calls[-1] == 2
    empty = elevation_at(np.empty((0, 2)), provider=counter, crs=2154)
    assert empty.empty


def test_return_source_and_errors():
    z, source = elevation_at([(0, 0)], provider=PLANE, crs=2154, return_source=True)
    assert source.tolist() == ["plane"]
    with pytest.raises(TypeError):
        elevation_at([(0, 0)], provider="ign")
    with pytest.raises(ValueError):
        elevation_at(gpd.GeoSeries([Point(0, 0)]), provider=PLANE)


def test_chain_provider_fills_gaps_in_order():
    holes = FunctionProvider(lambda x, y: np.where(x > 50, np.nan, 1.0), crs=2154, name="first")
    chain = ChainProvider([holes, PLANE])
    z, source = elevation_at([(0, 0), (100, 0)], provider=chain, crs=2154, return_source=True)
    assert z.tolist() == [1.0, 105.0] and source.tolist() == ["first", "plane"]
    nothing = FunctionProvider(lambda x, y: x * np.nan, crs=2154, name="empty")
    z, source = elevation_at([(0, 0)], provider=ChainProvider([nothing]), crs=2154, return_source=True)
    assert np.isnan(z.iloc[0]) and source.iloc[0] is None
    assert ChainProvider([PLANE]).sample(np.array([0.0]), np.array([0.0])).shape == (1,)
    with pytest.raises(ValueError):
        ChainProvider([])
    assert "plane" in repr(PLANE)


# ---------------------------------------------------------------- IGN


def test_ign_batches_and_resource_fallback(monkeypatch):
    requests = []

    def fake_post(url, payload, user_agent, timeout):
        lons = [float(v) for v in payload["lon"].split("|")]
        requests.append((payload["resource"], len(lons), user_agent))
        assert payload["zonly"] == "true"  # the service rejects JSON booleans
        if payload["resource"] == "lidar":  # no lidar east of 4.5
            return {"elevations": [-99999.0 if lon > 4.5 else 200.0 for lon in lons]}
        return {"elevations": [300.0 for _ in lons]}

    monkeypatch.setattr(elevation_module, "_post_json", fake_post)
    provider = IGNAltiProvider(resources=["lidar", "rge"], batch_size=2, requests_per_second=1000)
    z = provider.sample(np.array([4.0, 4.1, 4.2, 4.8, 4.9]), np.array([45.0] * 5))
    assert z.tolist() == [200.0, 200.0, 200.0, 300.0, 300.0]
    assert [r[:2] for r in requests] == [("lidar", 2), ("lidar", 2), ("lidar", 1), ("rge", 2)]
    assert requests[0][2] == "policosm" and provider.requests == 4


def test_ign_errors_and_retries(monkeypatch):
    with pytest.raises(ValueError):
        IGNAltiProvider(resources=[])
    with pytest.raises(ValueError):
        IGNAltiProvider(batch_size=0)
    monkeypatch.setattr(elevation_module, "_post_json", lambda *a: {"elevations": [1.0, 2.0]})
    with pytest.raises(ValueError):
        IGNAltiProvider(requests_per_second=1000).sample(np.array([4.0]), np.array([45.0]))
    attempts = []

    def flaky(*args):
        attempts.append(1)
        if len(attempts) == 1:
            raise OSError("timeout")
        if len(attempts) == 2:
            raise elevation_module.http.client.IncompleteRead(b"{", 10)
        return {"elevations": [5.0]}

    monkeypatch.setattr(elevation_module, "_post_json", flaky)
    monkeypatch.setattr(elevation_module.time, "sleep", lambda s: None)
    assert IGNAltiProvider(requests_per_second=1000).sample(np.array([4.0]), np.array([45.0])).tolist() == [5.0]
    monkeypatch.setattr(elevation_module, "_post_json", lambda *a: (_ for _ in ()).throw(OSError("down")))
    with pytest.raises(OSError):
        IGNAltiProvider(requests_per_second=1000, retries=1).sample(np.array([4.0]), np.array([45.0]))

    def http_error(code):
        def fail(*args):
            attempts.append(code)
            raise elevation_module.urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b'{"error": "bad zonly"}'))
        return fail

    attempts.clear()
    monkeypatch.setattr(elevation_module, "_post_json", http_error(400))
    with pytest.raises(ValueError, match="bad zonly"):
        IGNAltiProvider(requests_per_second=1000).sample(np.array([4.0]), np.array([45.0]))
    assert attempts == [400]  # not retried
    monkeypatch.setattr(elevation_module, "_post_json", http_error(503))
    with pytest.raises(elevation_module.urllib.error.HTTPError):
        IGNAltiProvider(requests_per_second=1000, retries=2).sample(np.array([4.0]), np.array([45.0]))
    assert attempts == [400, 503, 503, 503]


def test_default_provider():
    france = default_provider((4.8, 45.7, 4.9, 45.8))
    assert [type(p) for p in france.providers] == [IGNAltiProvider, CopernicusProvider]
    china = default_provider((121.4, 31.1, 121.5, 31.3))
    assert [type(p) for p in china.providers] == [CopernicusProvider]
    assert [type(p) for p in default_provider().providers] == [CopernicusProvider]


def test_auto_provider_is_chosen_from_the_points(monkeypatch):
    seen = []

    def fake_default(bounds, user_agent="policosm"):
        seen.append(bounds)
        return ChainProvider([FunctionProvider(lambda x, y: x * 0 + 7.0)])

    monkeypatch.setattr(elevation_module, "default_provider", fake_default)
    z = elevation_at([(4.83, 45.76), (4.84, 45.77)])
    assert z.tolist() == [7.0, 7.0]
    assert seen[0] == pytest.approx((4.83, 45.76, 4.84, 45.77))


# ---------------------------------------------------------------- rasters


def test_bilinear():
    array = np.array([[0.0, 10.0], [20.0, 30.0]])
    out = _bilinear(array, np.array([0.0, 0.5, 1.0, -0.1, 0.5]), np.array([0.0, 0.5, 1.0, 0.0, 1.5]))
    np.testing.assert_allclose(out[:3], [0.0, 15.0, 30.0])
    assert np.isnan(out[3:]).all()
    holes = _bilinear(np.array([[-9999, 1], [1, 1]]), np.array([0.5]), np.array([0.5]), nodata=-9999)
    assert np.isnan(holes[0])


@pytest.fixture
def dem(tmp_path):
    """A 1 m DEM in Lambert-93 over x 0..100, y 0..50, z = 100 + 0.05 x + 0.01 y (pixel centres)."""
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin

    cols, rows = np.meshgrid(np.arange(100) + 0.5, 50 - (np.arange(50) + 0.5))
    z = (100 + 0.05 * cols + 0.01 * rows).astype("float32")
    z[0, 0] = -9999
    path = tmp_path / "dem.tif"
    with rasterio.open(path, "w", driver="GTiff", width=100, height=50, count=1, dtype="float32", crs="EPSG:2154",
                       transform=from_origin(0, 50, 1, 1), nodata=-9999) as dst:
        dst.write(z, 1)
    return path


def test_raster_provider(dem):
    provider = RasterProvider(dem)
    assert provider.crs.to_epsg() == 2154
    z = elevation_at([(10.5, 20.5), (30.25, 10.75), (500, 500), (0.5, 49.5)], provider=provider, crs=2154)
    np.testing.assert_allclose(z[:2], [100 + 0.525 + 0.205, 100 + 0.05 * 30.25 + 0.01 * 10.75], atol=1e-4)
    assert np.isnan(z.iloc[2]) and np.isnan(z.iloc[3])  # outside, nodata
    assert RasterProvider(dem).sample(np.array([]), np.array([])).shape == (0,)
    assert np.isnan(RasterProvider(dem).sample(np.array([np.nan]), np.array([np.nan]))).all()
    assert np.isnan(RasterProvider(dem).sample(np.array([-500.0]), np.array([-500.0]))[0])
    assert RasterProvider("https://example.org/dem.tif")._path().startswith("/vsicurl/")


def test_copernicus_tiles(dem, tmp_path):
    assert copernicus_tile(4.83, 45.76) == "N45_00_E004_00"
    assert copernicus_tile(-0.5, -0.5) == "S01_00_W001_00"
    assert copernicus_tile(-73.9, 40.7) == "N40_00_W074_00"
    with pytest.raises(ValueError):
        CopernicusProvider(resolution=10)
    assert "GLO-90" in CopernicusProvider(90).name
    # a local "bucket": the tile of the point exists, the other one does not
    pytest.importorskip("rasterio")
    import rasterio
    from rasterio.transform import from_origin

    tile = tmp_path / "N45_00_E004_00.tif"
    with rasterio.open(tile, "w", driver="GTiff", width=10, height=10, count=1, dtype="float32", crs="EPSG:4326",
                       transform=from_origin(4.0, 46.0, 0.1, 0.1)) as dst:
        dst.write(np.full((10, 10), 250.0, dtype="float32"), 1)
    provider = CopernicusProvider(url_template=str(tmp_path / "{tile}.tif"))
    z = provider.sample(np.array([4.5, 6.5, 6.6]), np.array([45.5, 45.5, 45.5]))
    assert z[0] == 250.0 and np.isnan(z[1:]).all() and provider._missing == {"N45_00_E006_00"}


def test_grades_of_a_line_through_a_raster(dem):
    from policosm.geoNetworks.grades import add_grades

    edges = gpd.GeoDataFrame({"u": [1], "v": [2]}, geometry=[LineString([(10, 25), (90, 25)])], crs=2154)
    out = add_grades(edges, provider=RasterProvider(dem), spacing=10, smooth=0)
    assert out["grade"].iloc[0] == pytest.approx(0.05, abs=1e-4)
    assert out["climb"].iloc[0] == pytest.approx(4.0, abs=1e-3)
