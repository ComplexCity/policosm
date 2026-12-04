import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, Point, Polygon, box

from policosm.functions.boundaries import bounds, envelope, network_boundary
from policosm.functions.centroids import buildings_centroid, centroids, roads_centroid, weighted_centroid
from policosm.functions.kde import KDEResult, density_grid, grid, kernel_density
from policosm.functions.spatial_index import nearest_geometries, query, spatial_index

CRS = "EPSG:2154"


@pytest.fixture
def buildings():
    # a 10x10 building at the origin and a 20x20 one centred on (100, 0)
    return gpd.GeoDataFrame({"levels": [1, 3]}, geometry=[box(-5, -5, 5, 5), box(90, -10, 110, 10)], crs=CRS)


# ---------------------------------------------------------------- boundaries
def test_bounds(buildings, grid_edges):
    assert bounds(buildings) == [-5.0, -10.0, 110.0, 10.0]
    assert bounds(grid_edges.geometry) == [0.0, 0.0, 300.0, 300.0]
    with pytest.raises(ValueError):
        bounds(buildings.iloc[0:0])


def test_bounds_ignores_empty_geometries(buildings):
    with_empty = gpd.GeoDataFrame(geometry=[Polygon(), box(0, 0, 1, 1)], crs=CRS)
    assert bounds(with_empty) == [0.0, 0.0, 1.0, 1.0]


def test_envelope_methods(grid_edges):
    assert envelope(grid_edges).equals(box(0, 0, 300, 300))
    assert envelope(grid_edges, method="convex").area == pytest.approx(90_000)
    concave = envelope(grid_edges, method="concave", ratio=0.0)
    assert concave.area <= 90_000 + 1e-6
    buffered = envelope(grid_edges, buffer=10)
    assert buffered.bounds == pytest.approx((-10, -10, 310, 310))
    with pytest.raises(ValueError):
        envelope(grid_edges, method="alpha")
    with pytest.raises(ValueError):
        envelope(grid_edges, method="concave", ratio=2)
    with pytest.raises(ValueError):
        envelope(grid_edges.iloc[0:0])


def test_network_boundary(grid_edges, make_edges):
    boundary = network_boundary(grid_edges)
    assert boundary.crs == grid_edges.crs and boundary.area.iloc[0] == pytest.approx(90_000)
    # a single straight street has a degenerate hull, which is made a thin polygon
    line = make_edges([(1, 2, [(0, 0), (10, 0)])])
    assert network_boundary(line).geometry.iloc[0].geom_type == "Polygon"


# ---------------------------------------------------------------- centroids
def test_weighted_centroid():
    assert weighted_centroid(np.array([[0, 0], [10, 0]])).equals(Point(5, 0))
    assert weighted_centroid(np.array([[0, 0], [10, 0]]), [1, 3]).equals(Point(7.5, 0))
    assert weighted_centroid(gpd.GeoSeries([Point(0, 0), Point(0, 4)])).equals(Point(0, 2))
    with pytest.raises(ValueError):
        weighted_centroid(np.empty((0, 2)))
    with pytest.raises(ValueError):
        weighted_centroid(np.array([[0, 0]]), [1, 2])
    with pytest.raises(ValueError):
        weighted_centroid(np.array([[0, 0]]), [0])


def test_buildings_centroid(buildings):
    # areas 100 and 400 -> x = (0*100 + 100*400) / 500 = 80
    assert buildings_centroid(buildings).equals(Point(80, 0))
    assert buildings_centroid(buildings, weight=None).equals(Point(50, 0))
    # floor area: 100*1 and 400*3 -> x = 120000/1300
    floor = buildings.assign(floor=buildings.area * buildings.levels)
    assert buildings_centroid(floor, weight="floor").x == pytest.approx(120000 / 1300)
    assert buildings_centroid(buildings.assign(area=[1.0, 1.0])).equals(Point(50, 0))
    with pytest.raises(ValueError):
        buildings_centroid(buildings.iloc[0:0])
    assert len(centroids(buildings)) == 2


def test_roads_centroid(grid_edges, make_edges):
    assert roads_centroid(grid_edges).equals(Point(150, 150))
    # 100 m street at x in [0, 100] and 300 m street at x in [200, 500] -> (50*100 + 350*300) / 400
    streets = make_edges([(1, 2, [(0, 0), (100, 0)]), (3, 4, [(200, 0), (500, 0)])])
    assert roads_centroid(streets).x == pytest.approx(275.0)
    zero = make_edges([(1, 2, [(1, 1), (1, 1)])])
    assert roads_centroid(zero).equals(Point(1, 1))
    with pytest.raises(ValueError):
        roads_centroid(grid_edges.iloc[0:0])


# ---------------------------------------------------------------- kde
def test_grid():
    x, y = grid((0, 0, 10, 20), size=3)
    assert x.shape == (3, 3) and x[2, 0] == 10 and y[0, 2] == 20
    with pytest.raises(ValueError):
        grid((0, 0, 10, 20), size=1)
    with pytest.raises(ValueError):
        grid((0, 0, 0, 20))


def test_kernel_density_fixed_bandwidth_integrates_to_one():
    rng = np.random.default_rng(0)
    pts = rng.normal(0, 10, size=(200, 2))
    res = kernel_density(pts, bandwidth=5.0, bbox=(-100, -100, 100, 100), size=101)
    assert isinstance(res, KDEResult) and res.density.shape == (101, 101)
    cell = (200 / 100) ** 2
    assert res.density.sum() * cell == pytest.approx(1.0, rel=0.02)
    # density is highest near the mean of the sample
    i, j = np.unravel_index(res.density.argmax(), res.density.shape)
    assert abs(res.x[i, j]) < 10 and abs(res.y[i, j]) < 10
    assert res.evaluate([[0, 0]])[0] > res.evaluate([[50, 50]])[0]


def test_kernel_density_bandwidth_search_and_geodataframe_input(buildings):
    rng = np.random.default_rng(1)
    pts = gpd.GeoDataFrame(geometry=gpd.points_from_xy(*rng.normal(0, 10, size=(2, 60))), crs=CRS)
    res = kernel_density(pts, bandwidths=[1.0, 5.0, 50.0], cv=3, size=10)
    assert res.bandwidth == 5.0
    # polygon centroids (0, 0) and (100, 0) are collinear: the automatic bbox is padded by 3 bandwidths
    poly_res = kernel_density(buildings, bandwidth=10.0, size=5)
    assert poly_res.bbox == (-30.0, -30.0, 130.0, 30.0) and poly_res.density.shape == (5, 5)


def test_kernel_density_weights_shift_mass():
    pts = np.array([[0.0, 0.0], [100.0, 0.0]])
    res = kernel_density(pts, bandwidth=10.0, bbox=(-50, -50, 150, 50), weights=[1.0, 9.0], size=21)
    assert res.evaluate([[100, 0]])[0] > 5 * res.evaluate([[0, 0]])[0]


def test_kernel_density_errors():
    with pytest.raises(ValueError):
        kernel_density(np.array([[0.0, 0.0]]), bandwidth=1.0)
    with pytest.raises(ValueError):
        kernel_density(np.array([[0.0, 0.0], [1.0, 1.0]]), bandwidth=0)
    with pytest.raises(ValueError):
        kernel_density(np.array([0.0, 1.0, 2.0]), bandwidth=1)


def test_density_grid_reuses_kernel():
    pts = np.random.default_rng(2).uniform(0, 100, size=(50, 2))
    results = density_grid(pts, grid_sizes=(10, 20), bandwidth=10.0)
    assert set(results) == {10, 20}
    assert results[10].kernel is results[20].kernel and results[20].density.shape == (20, 20)
    with pytest.raises(ValueError):
        density_grid(pts, grid_sizes=())


# ---------------------------------------------------------------- spatial index
def test_spatial_index_query_and_nearest(grid_edges):
    tree = spatial_index(grid_edges)
    assert len(tree) == len(grid_edges)
    hits = query(grid_edges, box(140, 140, 160, 160))
    assert len(hits) == 0
    hits = query(grid_edges, Point(100, 100).buffer(1))
    assert len(hits) == 4
    # rows <predicate> geometry: edges within a large box, not the box within edges
    inside = query(grid_edges, box(-1, -1, 101, 101), predicate="within")
    assert len(inside) == 4
    assert len(query(grid_edges, box(-1, -1, 101, 101), predicate="contains")) == 0
    assert len(query(grid_edges, box(-1, -1, 101, 101), predicate=None)) > 4
    with pytest.raises(ValueError):
        query(grid_edges, box(0, 0, 1, 1), predicate="nonsense")
    nearest = nearest_geometries(grid_edges, [Point(150, 102), Point(1000, 1000)], max_distance=10)
    assert list(nearest.input_position) == [0]
    row = grid_edges.loc[nearest["index"].iloc[0]]
    assert row.geometry.equals(LineString([(100, 100), (200, 100)]))
    assert nearest.distance.iloc[0] == pytest.approx(2.0)
    assert len(nearest_geometries(grid_edges.iloc[0:0], [Point(0, 0)])) == 0
