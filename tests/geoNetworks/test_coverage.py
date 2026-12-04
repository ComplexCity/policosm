import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from policosm.geoNetworks import coverage as coverage_module
from policosm.geoNetworks.coverage import (IsochroneCoverage, coverage_by_mode, coverage_difference,
                                           isochrone_coverage)

# street 1 (0,0) - 2 (100,0) - 3 (200,0); grid of 10 cells of 20 m along y = 0


@pytest.fixture
def street(make_edges):
    return make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (200, 0)])])


BOUNDS = (0.0, -10.0, 200.0, 10.0)


def run(edges, origins, threshold, **kwargs):
    kwargs.setdefault("weight", None)
    kwargs.setdefault("cell_size", 20.0)
    kwargs.setdefault("buffer", 10.5)
    kwargs.setdefault("bounds", BOUNDS)
    return isochrone_coverage(edges, origins, threshold_s=threshold, **kwargs)


def test_overlap_of_two_isochrones(street):
    result = run(street, [1, 3], 100.0)
    assert isinstance(result, IsochroneCoverage)
    assert result.grid.shape == (1, 10) and result.total == 2.0
    # each end reaches 100 m: the isochrones meet around node 2 only
    assert result.grid[0].tolist() == [1, 1, 1, 1, 2, 2, 1, 1, 1, 1]
    assert result.node_score.to_dict() == {1: 1.0, 2: 2.0, 3: 1.0}
    np.testing.assert_allclose(result.share[0], result.grid[0] / 2)
    assert result.bounds == BOUNDS and result.extent == (0.0, 200.0, -10.0, 10.0)


def test_partial_edges_from_both_ends(street):
    # from node 1, 50 m: samples 5..45 reached
    half = run(street, [1], 50.0)
    assert half.grid[0].tolist() == [1, 1, 1, 0, 0, 0, 0, 0, 0, 0]  # cell 50 sees sample 45
    # from node 3, 145 m: node 2 at 100 m, then 45 m back along the first edge (x >= 55)
    back = run(street, [3], 145.0)
    assert back.grid[0].tolist() == [0, 0, 1, 1, 1, 1, 1, 1, 1, 1]


def test_directed_arcs(street):
    forward = run(street, [3], 1000.0, directed=True)
    assert np.nansum(forward.grid) == 1  # node 3 has no outgoing arc: only its own cell
    assert run(street, [1], 1000.0, directed=True).grid[0].tolist() == [1] * 10


def test_weights_repeated_origins_and_time_column(street):
    weighted = run(street, [1, 3], 100.0, origin_weights=[2.0, 1.0])
    assert weighted.total == 3.0 and weighted.grid[0].tolist() == [2, 2, 2, 2, 3, 3, 1, 1, 1, 1]
    repeated = run(street, [1, 1, 3], 100.0)
    assert repeated.grid[0].tolist() == weighted.grid[0].tolist()
    timed = street.assign(time=[10.0, 10.0])  # 10 m/s
    assert run(timed, [1], 10.0, weight="time").grid[0].tolist() == [1] * 5 + [1] + [0] * 4


def test_cells_far_from_streets_are_nan(street):
    result = run(street, [1], 100.0, bounds=(0.0, -10.0, 200.0, 50.0))
    assert result.grid.shape == (3, 10)
    assert np.isnan(result.grid[1:]).all() and np.isfinite(result.grid[0]).all()
    cells = result.to_cells()
    assert len(cells) == 10 and cells.crs == street.crs
    assert len(result.to_cells(dropna=False)) == 30
    assert cells.geometry.area.round(6).eq(400.0).all()
    # empty cells before the first street: geometries must still match their rows
    south = run(street, [1], 100.0, bounds=(0.0, -50.0, 200.0, 10.0))
    cells = south.to_cells()
    assert len(cells) == 10 and cells.geometry.notna().all()
    np.testing.assert_allclose(cells.geometry.centroid.x, cells.x)
    np.testing.assert_allclose(cells.geometry.centroid.y, cells.y)


def test_default_bounds_and_buffer(street):
    result = isochrone_coverage(street, [1], threshold_s=200.0, weight=None, cell_size=50.0)
    assert result.bounds[0] == 0.0 and result.grid.shape == (1, 4)
    assert result.threshold_s == 200.0 and len(result.samples) == 3 + 4 + 4


def test_polygons_score_at_and_difference(street):
    a = run(street, [1, 3], 100.0)
    polygons = a.to_polygons(bins=2)
    assert polygons[["lower", "upper"]].values.tolist() == [[0.5, 1.0]]  # every cell is 0.5 or 1.0
    raw = a.to_polygons(bins=[0, 1.5, 2.5], share=False)
    assert raw.lower.tolist() == [0.0, 1.5]
    assert raw.geometry.area.sum() == pytest.approx(10 * 400.0)
    with pytest.raises(ValueError):
        a.to_polygons(bins=[1, 0])
    points = gpd.GeoSeries([Point(95, 0), Point(10, 0), Point(500, 0)], crs=street.crs)
    assert a.score_at(points).tolist()[:2] == [2.0, 1.0] and np.isnan(a.score_at(points).iloc[2])
    assert a.score_at(gpd.GeoDataFrame(geometry=points)).iloc[0] == 2.0
    b = run(street, [1], 100.0)
    diff = coverage_difference(a, b)
    np.testing.assert_allclose(diff, a.share - b.share)
    np.testing.assert_allclose(coverage_difference(a, b, share=False), a.grid - b.grid)
    with pytest.raises(ValueError):
        coverage_difference(a, run(street, [1], 100.0, cell_size=40.0))


def test_plot(street):
    pytest.importorskip("matplotlib")
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    result = run(street, [1, 3], 100.0, label="demo")
    image = result.plot()
    assert image.axes.get_title() == "demo"
    assert image.get_clim() == (0.0, 1.0)  # scale to the highest share of this grid
    assert result.plot(vmax=2.0).get_clim() == (0.0, 2.0)
    half = run(street, [1, 3, 3, 3], 0.0)
    assert half.plot().get_clim()[1] == pytest.approx(0.75)
    fig, ax = plt.subplots()
    run(street, [1, 3], 100.0).plot(ax=ax, share=False)
    assert ax.get_title() == "1.66667 min coverage"
    plt.close("all")


def test_batches_give_the_same_result(grid_edges):
    origins = list(range(1000, 1016))
    one = isochrone_coverage(grid_edges, origins, threshold_s=150.0, weight=None, batch_size=1)
    many = isochrone_coverage(grid_edges, origins, threshold_s=150.0, weight=None, batch_size=64)
    np.testing.assert_array_equal(one.grid, many.grid)


def test_errors(street):
    with pytest.raises(ValueError):
        run(street, [], 10.0)
    with pytest.raises(KeyError):
        run(street, [42], 10.0)
    with pytest.raises(ValueError):
        run(street, [1], -1.0)
    with pytest.raises(ValueError):
        run(street, [1], 10.0, cell_size=0)
    with pytest.raises(ValueError):
        run(street, [1], 10.0, buffer=-1)
    with pytest.raises(ValueError):
        run(street, [1, 3], 10.0, origin_weights=[1.0])
    with pytest.raises(ValueError):
        run(street, [1], 10.0, origin_weights=[-1.0])
    with pytest.raises(ValueError):
        isochrone_coverage(street.to_crs(4326), [1])


# ---------------------------------------------------------------- by mode

@pytest.fixture
def buildings():
    # two buildings 10 m off the 4x4 grid (300 m x 300 m, nodes every 100 m)
    return gpd.GeoSeries([Point(50, -10), Point(250, 310)], crs="EPSG:2154")


def test_coverage_by_mode(grid_edges, buildings):
    edges = grid_edges.copy()
    edges.loc[edges.index[:3], "motorcar"] = False
    results = coverage_by_mode(edges, buildings, modes=("foot", "bicycle", "motorcar"), threshold_s=60.0,
                               cell_size=25.0)
    assert list(results) == ["foot", "bicycle", "motorcar"]
    shapes = {r.grid.shape for r in results.values()}
    assert len(shapes) == 1
    assert all(r.total == 2.0 and r.bounds == results["foot"].bounds for r in results.values())
    assert results["foot"].label == "foot, 1 min"
    covered = {mode: np.nansum(r.grid > 0) for mode, r in results.items()}
    assert covered["foot"] < covered["bicycle"]  # 1.33 m/s vs 4.17 m/s
    # the branch to the street is walked: 10 m at 1.33 m/s, then 60 m on foot within a minute
    foot = results["foot"]
    assert foot.score_at(gpd.GeoSeries([Point(50, 0)], crs=2154)).iloc[0] == 1.0
    assert foot.score_at(gpd.GeoSeries([Point(160, 0)], crs=2154)).iloc[0] == 0.0  # 110 m away: too far
    assert np.isnan(foot.score_at(gpd.GeoSeries([Point(150, 150)], crs=2154)).iloc[0])  # no street nearby


def test_coverage_by_mode_speeds_weights_and_options(grid_edges, buildings):
    gdf = gpd.GeoDataFrame(geometry=buildings.to_crs(4326))  # reprojected to the network CRS
    fast = coverage_by_mode(grid_edges, gdf, modes=["foot"], threshold_s=60.0, speeds_m_s={"foot": 10.0},
                            origin_weights=[3.0, 1.0], cell_size=25.0)["foot"]
    assert fast.total == 4.0 and np.nanmax(fast.grid) >= 3.0
    slow_car = coverage_by_mode(grid_edges, buildings, modes=["motorcar"], threshold_s=60.0, cell_size=25.0,
                                car_options={"traffic_factors": {"default": 0.1, "residential": 0.1}})["motorcar"]
    normal_car = coverage_by_mode(grid_edges, buildings, modes=["motorcar"], threshold_s=60.0,
                                  cell_size=25.0)["motorcar"]
    assert np.nansum(slow_car.grid > 0) < np.nansum(normal_car.grid > 0)


def test_coverage_by_mode_directed(make_grid, buildings):
    directed = make_grid(4, 100.0, directed=True)
    result = coverage_by_mode(directed, buildings, modes=["foot"], threshold_s=120.0, directed=True,
                              cell_size=25.0)["foot"]
    assert np.nanmax(result.grid) >= 1.0


def test_coverage_by_mode_travel_times(grid_edges, buildings):
    slow = lambda e: e.assign(time=e.geometry.length / 0.5)  # noqa: E731
    results = coverage_by_mode(grid_edges, buildings, modes=["foot"], threshold_s=120.0, cell_size=25.0,
                               travel_times={"foot:slow": slow})
    assert list(results) == ["foot", "foot:slow"]
    assert results["foot:slow"].label == "foot:slow, 2 min"
    assert np.nansum(results["foot:slow"].grid > 0) < np.nansum(results["foot"].grid > 0)
    # replacing a mode, and dropping the street of the first building: it is not counted
    near = lambda e: e[e.geometry.centroid.y > 50].assign(time=e.geometry.length / 1.33)  # noqa: E731
    only = coverage_by_mode(grid_edges, buildings, modes=["foot"], threshold_s=120.0, cell_size=25.0,
                            travel_times={"foot": near})
    assert list(only) == ["foot"] and np.nanmax(only["foot"].grid) == 1.0
    with pytest.raises(KeyError):
        coverage_by_mode(grid_edges, buildings, modes=[], travel_times={"foot:x": lambda e: e})
    with pytest.raises(ValueError):
        coverage_by_mode(grid_edges, buildings, modes=[], travel_times={"plane:x": slow})


def test_coverage_by_mode_origins_on_nodes(grid_edges):
    on_nodes = gpd.GeoSeries([Point(100, 0), Point(200, 100)], crs=2154)
    result = coverage_by_mode(grid_edges, on_nodes, modes=["foot"], threshold_s=60.0, cell_size=25.0)["foot"]
    assert result.total == 2.0 and np.nanmax(result.grid) >= 1.0


def test_coverage_by_mode_errors(grid_edges, buildings):
    with pytest.raises(ValueError):
        coverage_by_mode(grid_edges, buildings, modes=["plane"])
    with pytest.raises(ValueError):
        coverage_by_mode(grid_edges, buildings, access_speed_m_s=0)
    with pytest.raises(ValueError):
        coverage_by_mode(grid_edges.assign(motorcar=False), buildings, modes=["motorcar"])


def test_module_exported():
    import policosm.geoNetworks as gn

    assert gn.coverage is coverage_module
