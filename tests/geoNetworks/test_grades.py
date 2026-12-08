import logging

import numpy as np
import pytest

from policosm.geoFunctions.elevation import FunctionProvider
from policosm.geoNetworks import grades as grades_module
from policosm.geoNetworks.grades import (TERRAIN_COLUMNS, _sample_distances, add_grades, edge_profiles,
                                         node_elevations, oriented_terrain)

# terrain rising 5 m per 100 m eastwards
SLOPE = FunctionProvider(lambda x, y: 100 + 0.05 * x, crs=2154, name="slope")
# a 2 m bump centred on x = 50
BUMP = FunctionProvider(lambda x, y: 2.0 * np.exp(-((x - 50) / 10) ** 2), crs=2154, name="bump")


def test_sample_distances():
    positions, distances = _sample_distances(np.array([25.0, 0.0, 10.0]), 10.0)
    assert positions.tolist() == [0, 0, 0, 0, 1, 1, 2, 2]
    assert distances.tolist() == [0, 10, 20, 25, 0, 0, 0, 10]


def test_slope_on_a_grid(grid_edges):
    out = add_grades(grid_edges, provider=SLOPE, spacing=10, smooth=0, histogram=True)
    assert set(TERRAIN_COLUMNS) <= set(out.columns) and len(out) == len(grid_edges)
    east = out[(out["u"] + 1) == out["v"]]  # geometry goes east
    north = out[(out["u"] + 4) == out["v"]]
    np.testing.assert_allclose(east["grade"], 0.05)
    np.testing.assert_allclose(east["climb"], 5.0)
    np.testing.assert_allclose(east["descent"], 0.0, atol=1e-9)
    np.testing.assert_allclose(east["max_grade"], 0.05)
    np.testing.assert_allclose(north["grade"], 0.0, atol=1e-12)
    np.testing.assert_allclose(east["ele_v"] - east["ele_u"], 5.0)
    assert "grade" not in grid_edges.columns  # the input is not modified


def test_reversed_geometry_and_orientation(make_edges):
    edges = make_edges([(1, 2, [(100, 0), (0, 0)])])  # goes west: downhill
    out = add_grades(edges, provider=SLOPE, spacing=10, smooth=0, histogram=True)
    assert out["grade"].iloc[0] == pytest.approx(-0.05)
    assert out["descent"].iloc[0] == pytest.approx(5.0) and out["climb"].iloc[0] == pytest.approx(0.0)
    back = oriented_terrain(out, [False])
    assert back["grade"].iloc[0] == pytest.approx(0.05) and back["climb"].iloc[0] == pytest.approx(5.0)
    both = oriented_terrain(out, True)
    assert both["descent"].iloc[0] == pytest.approx(5.0)


def test_smoothing_and_flat_edges(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (200, 0)])])
    raw = add_grades(edges, provider=BUMP, spacing=5, smooth=0, histogram=True)
    smooth = add_grades(edges, provider=BUMP, spacing=5, smooth=30)
    assert raw["climb"].iloc[0] == pytest.approx(2.0, abs=0.01)
    assert 0 < smooth["climb"].iloc[0] < raw["climb"].iloc[0]
    assert smooth["ele_u"].iloc[0] == raw["ele_u"].iloc[0]  # ends are kept: edges stay connected
    bridge = add_grades(edges, provider=BUMP, spacing=5, smooth=0, flat=[True, False])
    assert bridge["climb"].iloc[0] == pytest.approx(0.0, abs=1e-6)
    named = add_grades(edges.assign(viaduct=[True, None]), provider=BUMP, spacing=5, flat="viaduct")
    assert named["climb"].iloc[0] == pytest.approx(0.0, abs=1e-6)
    # default: the bridge / tunnel columns of Roads
    auto = add_grades(edges.assign(bridge=[False, False], tunnel=[True, False]), provider=BUMP, spacing=5, smooth=0, histogram=True)
    assert auto["climb"].iloc[0] == pytest.approx(0.0, abs=1e-6)
    ignored = add_grades(edges.assign(tunnel=[True, False]), provider=BUMP, spacing=5, smooth=0, flat=None)
    assert ignored["climb"].iloc[0] == pytest.approx(2.0, abs=0.01)


def test_missing_elevations(make_edges, caplog):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (3, 4, [(1000, 0), (1100, 0)])])
    holes = FunctionProvider(lambda x, y: np.where((x > 30) & (x < 70) | (x > 500), np.nan, 0.05 * x), crs=2154)
    with caplog.at_level(logging.WARNING, logger=grades_module.__name__):
        out = add_grades(edges, provider=holes, spacing=10, smooth=0, histogram=True)
    assert out["grade"].iloc[0] == pytest.approx(0.05)  # holes inside a profile are interpolated
    assert out[list(TERRAIN_COLUMNS)].iloc[1].isna().all()
    assert "1 edges have no elevation" in caplog.text


def test_profiles_and_reuse(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (30, 0)])])
    profiles = edge_profiles(edges, provider=SLOPE, spacing=10)
    assert profiles["distance"].tolist() == [0, 10, 20, 30]
    assert profiles["edge"].unique().tolist() == edges.index.tolist()
    profiles["elevation"] = 0.0
    assert add_grades(edges, profiles=profiles)["grade"].iloc[0] == 0.0


def test_node_elevations(grid_edges):
    out = add_grades(grid_edges, provider=SLOPE, spacing=50, smooth=0, histogram=True)
    nodes = node_elevations(out)
    assert len(nodes) == 16 and nodes[1000] == 100.0 and nodes[1003] == pytest.approx(115.0)
    with pytest.raises(KeyError):
        node_elevations(grid_edges)


def test_errors(grid_edges):
    with pytest.raises(ValueError):
        add_grades(grid_edges.to_crs(4326), provider=SLOPE)
    with pytest.raises(ValueError):
        add_grades(grid_edges, provider=SLOPE, spacing=0)
    with pytest.raises(ValueError):
        add_grades(grid_edges, provider=SLOPE, smooth=-1)
    with pytest.raises(ValueError):
        add_grades(grid_edges, provider=SLOPE, flat=[True])


def test_module_exported():
    import policosm.geoNetworks as gn

    assert gn.grades is grades_module


def test_max_grade_ignores_the_short_last_step(make_edges):
    # 21 m edge, samples at 0, 10, 20, 21: a 0.5 m jump in the last metre must not give a 50 % grade
    jump = FunctionProvider(lambda x, y: np.where(x > 20.5, 0.5, 0.0), crs=2154)
    out = add_grades(make_edges([(1, 2, [(0, 0), (21, 0)])]), provider=jump, spacing=10, smooth=0, histogram=True)
    assert out["max_grade"].iloc[0] == pytest.approx(0.5 / 11)


def test_bridge_nodes_are_interpolated_between_the_banks(make_edges):
    # banks at 100 m (x <= 0 and x >= 300), river at 80 m below a 3-segment bridge
    valley = FunctionProvider(lambda x, y: np.where((x > 0) & (x < 300), 80.0, 100.0 + 0.01 * x), crs=2154)
    edges = make_edges([(1, 2, [(-50, 0), (0, 0)]), (2, 3, [(0, 0), (100, 0)], {"bridge": True}),
                        (3, 4, [(100, 0), (200, 0)], {"bridge": True}), (4, 5, [(200, 0), (300, 0)], {"bridge": True}),
                        (5, 6, [(300, 0), (350, 0)])], bridge=False)
    out = add_grades(edges, provider=valley, spacing=10, smooth=0, histogram=True)
    bridge = out[out["bridge"]]
    np.testing.assert_allclose(bridge["ele_u"], [100.0, 101.0, 102.0])  # 100 -> 103 linearly
    np.testing.assert_allclose(bridge["ele_v"], [101.0, 102.0, 103.0])
    np.testing.assert_allclose(bridge["grade"], 0.01)
    assert out["climb"].max() == pytest.approx(1.0)  # no dive into the river
    # without u / v columns the structure keeps its raw ends
    raw = add_grades(edges.drop(columns=["u", "v"]), provider=valley, spacing=10, smooth=0, histogram=True)
    assert raw["ele_v"].iloc[1] == 80.0
    # a structure touching no ordinary edge keeps the ground model
    alone = add_grades(edges.iloc[1:4], provider=valley, spacing=10, smooth=0, histogram=True)
    assert alone["ele_v"].iloc[0] == 80.0


# ---------------------------------------------------------------- histogram, sections, arcs

def test_hist_columns_and_bins():
    from policosm.geoNetworks.grades import BIN_GRADES, GRADE_BINS, HIST_COLUMNS

    assert len(HIST_COLUMNS) == len(BIN_GRADES) == len(GRADE_BINS) - 1 == 13
    assert HIST_COLUMNS[0] == "len_-inf_-20" and HIST_COLUMNS[6] == "len_-1_1" and HIST_COLUMNS[-1] == "len_20_inf"
    np.testing.assert_allclose(GRADE_BINS, -GRADE_BINS[::-1])  # symmetric: reversing mirrors the bins
    np.testing.assert_allclose(BIN_GRADES, -BIN_GRADES[::-1])
    assert all(lo <= g <= hi for g, lo, hi in zip(BIN_GRADES, GRADE_BINS[:-1], GRADE_BINS[1:]))


def test_histogram_of_a_slope_and_a_bump(make_edges):
    from policosm.geoNetworks.grades import HIST_COLUMNS

    edges = make_edges([(1, 2, [(0, 0), (100, 0)])])
    slope = add_grades(edges, provider=SLOPE, spacing=10, smooth=0, histogram=True)
    hist = slope[list(HIST_COLUMNS)].iloc[0]
    assert hist["len_3_6"] == pytest.approx(100.0) and hist.sum() == pytest.approx(100.0)
    bump = add_grades(edges, provider=FunctionProvider(lambda x, y: np.where(x < 50, 0.08 * x, 4 - 0.08 * (x - 50)),
                                                       crs=2154), spacing=10, smooth=0, histogram=True)
    hist = bump[list(HIST_COLUMNS)].iloc[0]
    assert hist["len_6_10"] == pytest.approx(50.0) and hist["len_-10_-6"] == pytest.approx(50.0)
    assert bump["grade"].iloc[0] == pytest.approx(0.0, abs=1e-9)


def test_grade_sections_from_hist_climb_or_nothing(make_edges):
    from policosm.geoNetworks.grades import HIST_COLUMNS, grade_sections

    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (300, 0)])])
    graded = add_grades(edges, provider=SLOPE, spacing=10, smooth=0, histogram=True)
    lengths, grades = grade_sections(graded)
    assert lengths.shape == grades.shape == (2, 13)
    np.testing.assert_allclose(lengths.sum(axis=1), [100, 200])
    assert grades[0, lengths[0].argmax()] == pytest.approx(0.045)
    # histogram rescaled to the geometry length (edges split after add_grades), unknown terrain is flat
    half = graded.copy()
    half[list(HIST_COLUMNS)] = half[list(HIST_COLUMNS)] * 2
    half.loc[half.index[1], list(HIST_COLUMNS)] = np.nan
    lengths, grades = grade_sections(half)
    np.testing.assert_allclose(lengths.sum(axis=1), [100, 200])
    assert lengths[1, 6] == pytest.approx(200) and grades[1, 6] == 0.0

    climb_only = graded.drop(columns=list(HIST_COLUMNS))
    climb_only.loc[climb_only.index[1], ["climb", "descent"]] = [3.0, 1.0]
    lengths, grades = grade_sections(climb_only)
    assert lengths.shape == (2, 2)
    np.testing.assert_allclose(lengths[0], [100, 0])
    np.testing.assert_allclose(grades[0], [0.05, -0.05])
    np.testing.assert_allclose(lengths[1], [150, 50])  # 3 m up and 1 m down at the same 2 % grade
    np.testing.assert_allclose(grades[1], [0.02, -0.02])

    lengths, grades = grade_sections(edges)
    assert lengths.shape == (2, 1) and not grades.any()


def test_to_arcs(make_edges):
    from policosm.geoNetworks.grades import HIST_COLUMNS, to_arcs

    edges = make_edges([(1, 2, [(0, 0), (100, 0)]), (2, 3, [(100, 0), (100, 100)], {"one_way": True})])
    graded = add_grades(edges, provider=SLOPE, spacing=10, smooth=0, histogram=True)
    arcs = to_arcs(graded)
    assert len(arcs) == 4 and arcs["forward"].tolist() == [True, True, False, False]
    assert arcs["edge"].tolist() == list(graded.index) * 2
    back = arcs.iloc[2]
    assert (back["u"], back["v"]) == (2, 1)
    assert back.geometry.coords[0] == (100, 0)
    assert back["grade"] == pytest.approx(-0.05) and back["descent"] == pytest.approx(5.0)
    assert back["ele_u"] == pytest.approx(arcs.iloc[0]["ele_v"])
    assert back["len_-6_-3"] == pytest.approx(100.0) and back["len_3_6"] == 0.0
    assert arcs.crs == graded.crs and set(HIST_COLUMNS) <= set(arcs.columns)
    one_way = to_arcs(graded, one_way="one_way")
    assert len(one_way) == 3
    plain = to_arcs(edges)  # no terrain columns
    assert len(plain) == 4
