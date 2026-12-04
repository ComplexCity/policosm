import numpy as np
import pandas as pd
import pytest

from policosm import _backend
from policosm.geoNetworks.concentric import (concentric_measures, planar_null, ring_profiles, shuffle_places,
                                             urban_null_counts, z_scores)
from policosm.geoNetworks.convert import to_compact_graph
from policosm.geoNetworks.proximity import facility_counts, link_places
from policosm.geoNetworks.travel_time import add_travel_time

BACKENDS = ["scipy"] + (["graph_tool"] if _backend.HAS_GRAPH_TOOL else [])


@pytest.fixture
def timed(grid_edges):
    return add_travel_time(grid_edges, speed_m_s=1.0)  # 100 s per block


@pytest.mark.parametrize("backend", BACKENDS)
def test_ring_profiles_on_grid(timed, backend):
    # corner 1000: 1 node at 0 s, 2 at 100 s, 3 at 200 s, 4 at 300 s
    places = [1000, 1001, 1005, 1005, 1015]
    profiles = ring_profiles(timed, pd.Series([1000, np.nan], index=["a", "b"]), places,
                             ["x", "y", "x", "x", "y"], rings=[50, 150, 250], backend=backend, batch_size=1)
    a = profiles.loc["a"]
    assert a["nodes"].tolist() == [1, 2, 3]
    # edges whose farther end is in the ring: none, 2 (from the corner), 4 (to the 3 nodes at 200 s)
    assert a["length"].tolist() == [0, 200, 400]
    assert a["x"].tolist() == [1, 0, 2] and a["y"].tolist() == [0, 1, 0]  # 1015 is 600 s away
    assert profiles.loc["b"].isna().all()
    # ring sums equal the facility counts within the last limit
    total = facility_counts(timed, [1000], places, ["x", "y", "x", "x", "y"], threshold=250, backend=backend)
    assert profiles.loc["a"][["x", "y"]].groupby(level=0).sum().tolist() == total.iloc[0].tolist()


def test_ring_profiles_errors(timed):
    with pytest.raises(KeyError):
        ring_profiles(timed, [42])
    with pytest.raises(KeyError):
        ring_profiles(timed, [1000], [42])
    with pytest.raises(ValueError):
        ring_profiles(timed, [1000], network=False)
    with pytest.raises(ValueError):
        ring_profiles(timed, [1000], [1000], ["a", "b"])
    with pytest.raises(ValueError):
        ring_profiles(timed, [1000], rings=[])
    only_places = ring_profiles(timed, [1000], [1000], network=False, rings=[10])
    assert list(only_places.columns.get_level_values(0)) == ["places"]


def test_concentric_measures_on_grid(grid_edges):
    measures = concentric_measures(grid_edges, [1000, 1005], max_order=7)
    corner = measures.loc[0]
    assert corner["size"].tolist() == [2, 3, 4, 3, 2, 1, 0]
    assert corner["degree"].tolist() == [2, 4, 6, 6, 4, 2, 0]
    assert corner["convergence"].iloc[1] == pytest.approx(4 / 3)
    # ring 1: two neighbours reached with p = 1/2 each
    assert corner["accessibility"].iloc[0] == pytest.approx(2.0)
    assert corner["symmetry"].iloc[0] == pytest.approx(1.0)
    # ring 2 of the corner: p = 1/4, 1/2, 1/4 -> exp(H) = 2^1.5
    assert corner["accessibility"].iloc[1] == pytest.approx(2 ** 1.5)
    assert np.isnan(corner["convergence"].iloc[6])
    inner = measures.loc[1]
    assert inner["size"].iloc[0] == 4 and inner["symmetry"].iloc[0] == pytest.approx(1.0)
    assert (measures["symmetry"].dropna() <= 1 + 1e-12).all().all()


def test_concentric_measures_errors(grid_edges):
    with pytest.raises(ValueError):
        concentric_measures(grid_edges, [1000], max_order=0)
    with pytest.raises(KeyError):
        concentric_measures(grid_edges, [42])
    assert concentric_measures(grid_edges, pd.Series([np.nan])).isna().all().all()


def test_shuffle_places_stays_in_group():
    places = pd.Series([1, 2, 3, np.nan], index=list("abcd"))
    candidates = pd.Series([10, 11, 20, np.nan])
    moved = shuffle_places(places, candidates, groups=["A", "A", "B", "A"],
                           candidate_groups=["A", "A", "B", "B"], seed=0)
    assert set(moved[["a", "b"]]) <= {10, 11} and moved["c"] == 20 and np.isnan(moved["d"])
    kept = shuffle_places(places, candidates, groups=["C", "A", "A", "A"], candidate_groups=["A"] * 4, seed=0)
    assert kept["a"] == 1  # no candidate in group C
    again = shuffle_places(places, candidates, seed=3)
    assert again.equals(shuffle_places(places, candidates, seed=3))
    with pytest.raises(ValueError):
        shuffle_places(places, [np.nan])


def test_urban_null_and_z_scores(timed):
    nodes = sorted(set(timed["u"]) | set(timed["v"]))
    places = pd.Series([1000, 1000, 1001])
    observed = facility_counts(timed, nodes, places, ["s", "s", "d"], threshold=150)
    mean, std = urban_null_counts(timed, nodes, places, ["s", "s", "d"], candidates=nodes, runs=30,
                                  threshold=150, seed=1)
    assert mean.shape == observed.shape and (std >= 0).all().all()
    # moving one facility uniformly: each node is within 150 s of 3-5 of 16 nodes
    assert mean["d"].between(3 / 16 - 0.2, 5 / 16 + 0.2).all()
    z = z_scores(observed, mean, std)
    assert z.loc[0, "s"] > 0  # the corner holds both s facilities
    same = z_scores(observed, observed, observed * 0)
    assert (same == 0).all().all()
    with pytest.raises(ValueError):
        urban_null_counts(timed, nodes, places, ["s", "s", "d"], candidates=nodes, runs=1)


def test_planar_null(grid_edges):
    null = planar_null(grid_edges, seed=0)
    assert set(null["u"]) | set(null["v"]) == set(grid_edges["u"]) | set(grid_edges["v"])
    assert null["length"].sum() >= grid_edges.length.sum() - 1e-9
    assert null["length"].sum() <= grid_edges.length.sum() + 100 * np.sqrt(2) + 1e-9
    graph = to_compact_graph(null)
    assert _backend.connected_components(graph)[0] == 1
    assert null.crs == grid_edges.crs and null["foot"].all()
    short = planar_null(grid_edges, seed=0, length_ratio=0.1)
    assert len(short) == 15  # only the spanning tree
    network, o_nodes, f_nodes = link_places(null, [(50, 10)], [(250, 300)])
    assert o_nodes.notna().all() and f_nodes.notna().all()
    with pytest.raises(ValueError):
        planar_null(grid_edges.iloc[:1])
