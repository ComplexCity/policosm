import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from policosm import _backend
from policosm.geoNetworks.proximity import (facility_counts, facility_counts_tiled, fifteen_minute_score,
                                            link_places, tiles)
from policosm.geoNetworks.travel_time import add_travel_time, reachable_nodes

BACKENDS = ["scipy"] + (["graph_tool"] if _backend.HAS_GRAPH_TOOL else [])


@pytest.fixture
def timed(grid_edges):
    return add_travel_time(grid_edges, speed_m_s=1.0)  # 100 m blocks: 100 s each


def brute_force(edges, origins, facilities, categories, threshold, directed=False):
    out = {}
    for origin in origins:
        reached = reachable_nodes(edges, [origin], cutoff=threshold, directed=directed)
        out[origin] = pd.Series([c for f, c in zip(facilities, categories) if f in reached.index]).value_counts()
    return pd.DataFrame(out).T.fillna(0.0)


@pytest.mark.parametrize("backend", BACKENDS)
def test_counts_match_brute_force(timed, backend):
    nodes = sorted(set(timed["u"]) | set(timed["v"]))
    facilities = [nodes[0], nodes[0], nodes[5], nodes[10], nodes[15]]
    categories = ["school", "doctor", "school", "bakery", "school"]
    counts = facility_counts(timed, nodes, facilities, categories, threshold=250, backend=backend, batch_size=2)
    assert list(counts.columns) == ["bakery", "doctor", "school"]
    expected = brute_force(timed, nodes, facilities, categories, 250).reindex(columns=counts.columns).fillna(0.0)
    np.testing.assert_allclose(counts.to_numpy(), expected.to_numpy())


@pytest.mark.parametrize("backend", BACKENDS)
def test_directed_counts_use_origin_to_facility_time(make_edges, backend):
    # one-way chain 1 -> 2 -> 3: 1 reaches 3 in 200 s, 3 cannot reach 1
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (200, 0)])])
    edges = add_travel_time(edges, speed_m_s=1.0)
    counts = facility_counts(edges, pd.Series([1, 3]), [3], threshold=250, directed=True, backend=backend)
    assert counts["all"].tolist() == [1.0, 1.0]  # 3 is its own facility
    counts = facility_counts(edges, pd.Series([1, 3]), [1], threshold=250, directed=True, backend=backend)
    assert counts["all"].tolist() == [1.0, 0.0]  # from 3 one cannot reach 1


def test_unlinked_and_errors(timed):
    origins = pd.Series([1000, np.nan], index=["a", "b"])
    counts = facility_counts(timed, origins, pd.Series([1000, np.nan]), threshold=0)
    assert counts.loc["a", "all"] == 1.0 and np.isnan(counts.loc["b", "all"])
    empty = facility_counts(timed, [1000], [], threshold=100)
    assert empty.empty or (empty.fillna(0) == 0).all().all()
    with pytest.raises(KeyError):
        facility_counts(timed, [1000], [42], threshold=100)
    with pytest.raises(ValueError):
        facility_counts(timed, [1000], [1000], ["a", "b"], threshold=100)
    with pytest.raises(ValueError):
        facility_counts(timed, [1000], [1000], threshold=-1)


def test_fifteen_minute_score():
    counts = pd.DataFrame({"school": [2, 0, np.nan], "doctor": [1, 1, 0]}, index=list("xyz"))
    assert fifteen_minute_score(counts).tolist()[:2] == [1.0, 0.5] and np.isnan(fifteen_minute_score(counts)["z"])
    assert fifteen_minute_score(counts, minimum={"school": 2, "doctor": 2}).tolist()[:2] == [0.5, 0.0]
    assert fifteen_minute_score(counts, categories=["doctor"]).tolist() == [1.0, 1.0, 0.0]
    with pytest.raises(KeyError):
        fifteen_minute_score(counts, categories=["pool"])
    with pytest.raises(ValueError):
        fifteen_minute_score(counts, categories=[])
    with pytest.raises(ValueError):
        fifteen_minute_score(counts, minimum={"school": 1})


def test_tiles():
    parts = list(tiles((0, 0, 250, 100), size=100, buffer=10))
    assert len(parts) == 3
    core, extended = parts[-1]
    assert core.bounds == (200, 0, 250, 100) and extended.bounds == (190, -10, 260, 110)
    with pytest.raises(ValueError):
        list(tiles((0, 0, 1, 1), size=0, buffer=1))


@pytest.mark.parametrize("backend", BACKENDS)
def test_tiled_equals_untiled(make_grid, backend):
    edges = make_grid(8, 100.0)  # 700 m x 700 m
    rng = np.random.default_rng(1)
    buildings = gpd.GeoSeries([Point(x, y) for x, y in rng.uniform(0, 700, (40, 2))], crs=edges.crs)
    pois = gpd.GeoSeries([Point(x, y) for x, y in rng.uniform(0, 700, (15, 2))], crs=edges.crs)
    kinds = ["shop", "school", "park"] * 5
    walk = lambda e: add_travel_time(e, speed_m_s=1.0)  # noqa: E731
    tiled = facility_counts_tiled(edges, buildings, pois, kinds, threshold=300, tile_size=250, buffer=320,
                                  travel_time=walk, backend=backend)
    network, b_nodes, p_nodes = link_places(edges, buildings, pois, max_distance=200)
    whole = facility_counts(walk(network), b_nodes, p_nodes, kinds, threshold=300, backend=backend)
    pd.testing.assert_frame_equal(tiled, whole, check_dtype=False)
    # GeoDataFrame input in another CRS, no categories, default buffer and travel time
    default = facility_counts_tiled(edges, gpd.GeoDataFrame(geometry=buildings.to_crs(4326)), pois, threshold=300)
    assert list(default.columns) == ["all"] and default["all"].notna().all()


def test_tiled_skips_empty_tiles(grid_edges):
    far = gpd.GeoSeries([Point(10_000, 10_000), Point(50, 0)], crs=grid_edges.crs)
    out = facility_counts_tiled(grid_edges, far, far.iloc[[1]], threshold=100, tile_size=500)
    assert np.isnan(out["all"].iloc[0]) and out["all"].iloc[1] == 1.0
    empty = facility_counts_tiled(grid_edges, far.iloc[[]], far, threshold=100)
    assert empty.empty


@pytest.mark.parametrize("backend", BACKENDS)
def test_distance_rows_and_reversed_graph(backend):
    g = _backend.build_compact_graph([0, 1], [1, 2], [1.0, 2.0], directed=True)
    rows = _backend.distance_rows(g, [0, 2], limit=2.5, backend=backend)
    np.testing.assert_allclose(rows, [[0, 1, np.inf], [np.inf, np.inf, 0]])
    back = _backend.distance_rows(_backend.reversed_graph(g), [2], backend=backend)
    np.testing.assert_allclose(back, [[3, 2, 0]])
    assert _backend.reversed_graph(_backend.build_compact_graph([0], [1], [1.0], directed=False)).directed is False
    assert _backend.distance_rows(g, [], backend=backend).shape == (0, 3)


def test_link_places(grid_edges):
    from shapely.geometry import Polygon

    houses = gpd.GeoDataFrame(geometry=[Point(50, -10), Point(150, 110)], index=["h1", "h2"], crs=grid_edges.crs)
    shops = [Point(55, -12), Polygon([(240, 140), (260, 140), (260, 160), (240, 160)])]
    network, h, s = link_places(grid_edges, houses.to_crs(4326), shops)
    assert list(h.index) == ["h1", "h2"] and len(s) == 2 and h.notna().all() and s.notna().all()
    # the shop next to h1 snaps to the street, not to h1's connector
    connectors = network[network["layer"] == "virtual"]
    assert not ({s.iloc[0]} & set(connectors["u"]) & set(connectors["v"]) - {s.iloc[0]})
    _, h2, s2 = link_places(grid_edges, gpd.GeoSeries([Point(0, 1)]), [Point(1, 1)], crs=grid_edges.crs)
    assert h2.notna().all() and s2.notna().all()
