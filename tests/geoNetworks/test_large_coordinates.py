"""Geometric tests must not depend on where the network is: projected coordinates are often in the millions."""
import numpy as np
import pytest
from shapely import affinity

from policosm.geoNetworks.metrics import local_metrics
from policosm.geoNetworks.space_syntax import angular_integration, dual_graph
from policosm.geoNetworks.strokes import COINS, stroke_metrics

OFFSET = (1_840_000.0, 5_170_000.0)  # Lyon in EPSG:3946


@pytest.fixture
def pair(make_grid):
    # 20 m blocks: closer than the relative tolerance of np.allclose at 5e6 m
    local = make_grid(5, 20.0)
    far = local.copy()
    far["geometry"] = local.geometry.apply(lambda g: affinity.translate(g, *OFFSET))
    return local, far


def test_strokes_do_not_depend_on_offset(pair):
    local, far = (stroke_metrics(COINS(edges)) for edges in pair)
    assert len(local) == len(far)
    assert local["n_segments"].sum() == far["n_segments"].sum() == 40  # no segment dropped
    assert sorted(local.length.round(6)) == sorted(far.length.round(6))


def test_angular_integration_does_not_depend_on_offset(pair):
    local, far = (angular_integration(dual_graph(edges)) for edges in pair)
    np.testing.assert_allclose(np.sort(local.to_numpy()), np.sort(far.to_numpy()))


def test_local_metrics_does_not_depend_on_offset(pair):
    local, far = (local_metrics(edges, radius=2) for edges in pair)
    np.testing.assert_allclose(local.sort_index().to_numpy(dtype=float), far.sort_index().to_numpy(dtype=float))
