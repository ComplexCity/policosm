"""Regression scenarios of the legacy graph_tool implementation, plus new edge cases."""

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString

from policosm.geoNetworks.simplify import (
    simplify,
    simplify_directed_as_dataframe,
    simplify_undirected_as_dataframe,
)

COLUMNS = ['osm_id', 'u', 'v', 'highway', 'one_way', 'level', 'lanes', 'width', 'bicycle', 'bicycle_safety',
           'foot', 'foot_safety', 'max_speed', 'motorcar', 'geometry']
ATTRS = (True, 3, 2, 2.0, True, 0, True, 0, 30, True)

# node positions so that geometries are consistent with u -> v
POS = {i: (float(i), 0.0) for i in range(1, 10)}


def frame(edges, positions=POS):
    rows = [(f'{i}-{k}', u, v, h) + ATTRS + (LineString([positions[u], positions[v]]),)
            for k, (i, u, v, h) in enumerate((10 + k, u, v, h) for k, (u, v, h) in enumerate(edges))]
    df = pd.DataFrame.from_records(rows, index='osm_id', columns=COLUMNS)
    return gpd.GeoDataFrame(df, geometry='geometry', crs='EPSG:2154')


def canonical(path):
    """Rotate a closed path so it starts at its smallest node (ring anchors are arbitrary)."""
    if path[0] == path[-1] and len(path) > 2 and all(path.count(n) == 1 for n in path[1:-1]):
        ring = path[:-1]
        i = ring.index(min(ring))
        ring = ring[i:] + ring[:i]
        return tuple(ring + [ring[0]])
    return tuple(path)


def paths(df):
    return sorted(canonical(list(p)) for p in df.path)


def by_path(df):
    return {canonical(list(p)): row for p, (_, row) in zip(df.path, df.iterrows())}


# --------------------------------------------------------------------------- directed

class TestDirected:
    def test_two_way_chain(self):
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 4, 'a'),
                                                   (4, 3, 'a'), (3, 2, 'a'), (2, 1, 'a')]))
        assert paths(df) == [(1, 2, 3, 4), (4, 3, 2, 1)]
        geoms = {tuple(p): g for p, g in zip(df.path.map(tuple), df.geometry)}
        assert geoms[(1, 2, 3, 4)].equals(LineString([(1, 0), (2, 0), (3, 0), (4, 0)]))
        assert list(geoms[(4, 3, 2, 1)].coords) == [(4, 0), (3, 0), (2, 0), (1, 0)]
        assert df.index.name == 'edge_id'
        assert set(df.u) == {1, 4} and set(df.v) == {1, 4}

    def test_two_way_ring(self):
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 4, 'a'), (4, 3, 'a'),
                                                   (3, 2, 'a'), (2, 1, 'a'), (1, 4, 'a'), (4, 1, 'a')]))
        assert len(df) == 2
        anchor = df.u.iloc[0]
        assert (df.u == anchor).all() and (df.v == anchor).all()
        assert sorted(paths(df)) == [(1, 2, 3, 4, 1), (1, 4, 3, 2, 1)]

    def test_two_way_chain_highway_change(self):
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 4, 'a'), (4, 3, 'b'),
                                                   (3, 2, 'a'), (2, 1, 'a')]))
        assert paths(df) == [(1, 2, 3), (3, 2, 1), (3, 4), (4, 3)]

    def test_two_way_ring_highway_change(self):
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 4, ''), (4, 3, 'b'),
                                                   (3, 2, 'a'), (2, 1, 'a'), (1, 4, 'a'), (4, 1, 'a')]))
        assert paths(df) == [(3, 2, 1, 4), (3, 4), (4, 1, 2, 3), (4, 3)]

    def test_long_two_way_chain(self):
        forward = [(i, i + 1, 'a') for i in range(1, 8)]
        backward = [(i + 1, i, 'a') for i in range(1, 8)]
        df = simplify_directed_as_dataframe(frame(forward + backward))
        assert paths(df) == [tuple(range(1, 9)), tuple(range(8, 0, -1))]

    def test_one_way_chain(self):
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 4, 'a')]))
        assert paths(df) == [(1, 2, 3, 4)]
        assert df.geometry.iloc[0].length == 3.0

    def test_one_way_ring(self):
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 4, 'a'), (4, 1, 'a')]))
        assert paths(df) == [(1, 2, 3, 4, 1)]
        assert df.geometry.iloc[0].is_closed

    def test_one_way_chain_highway_change(self):
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 4, 'b')]))
        assert paths(df) == [(1, 2, 3), (3, 4)]

    def test_one_way_ring_highway_change(self):
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 4, 'a'), (4, 1, 'b')]))
        assert paths(df) == [(1, 2, 3, 4), (4, 1)]

    def test_long_one_way_chain(self):
        df = simplify_directed_as_dataframe(frame([(i, i + 1, 'a') for i in range(1, 8)]))
        assert paths(df) == [tuple(range(1, 9))]

    def test_complicated(self):
        df = simplify_directed_as_dataframe(frame([
            (1, 2, 'a'), (2, 3, 'a'), (3, 4, 'a'), (4, 5, 'p'), (5, 6, 'r'), (6, 7, 'r'), (7, 5, 'r'),
            (4, 8, 'f'), (8, 9, 'f'), (9, 1, 'f'), (1, 9, 'b'), (9, 8, 'b'), (8, 4, 'b')]))
        rows = by_path(df)
        assert sorted(rows) == [(1, 2, 3, 4), (1, 9, 8, 4), (4, 5), (4, 8, 9, 1), (5, 6, 7, 5)]
        assert rows[(1, 9, 8, 4)].highway == 'b'
        assert rows[(1, 2, 3, 4)].highway == 'a'
        assert rows[(4, 5)].highway == 'p'
        assert rows[(4, 8, 9, 1)].highway == 'f'
        assert rows[(5, 6, 7, 5)].highway == 'r'

    def test_osm_id_truncated_and_attributes_kept(self):
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a')]))
        assert df.osm_id.iloc[0] == '10'
        assert df.max_speed.iloc[0] == 30 and df.crs == 'EPSG:2154'

    def test_two_way_node_with_unequal_directions_is_kept(self):
        # 1 -> 2 -> 3 is 'a' but 3 -> 2 -> 1 changes class at 2
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 2, 'a'), (2, 1, 'b')]))
        assert paths(df) == [(1, 2), (2, 1), (2, 3), (3, 2)]

    def test_self_loop_node_is_kept(self):
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 2, 'a'), (2, 3, 'a')]))
        assert paths(df) == [(1, 2), (2, 2), (2, 3)]

    def test_dead_end_pair_is_not_merged(self):
        # 1 -> 2 -> 1: in=1, out=1 but predecessor == successor
        df = simplify_directed_as_dataframe(frame([(1, 2, 'a'), (2, 1, 'a')]))
        assert paths(df) == [(1, 2), (2, 1)]


# --------------------------------------------------------------------------- undirected

class TestUndirected:
    def test_chain(self):
        df = simplify_undirected_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 4, 'a')]))
        assert paths(df) == [(1, 2, 3, 4)]
        row = df.iloc[0]
        assert {row.u, row.v} == {1, 4}
        assert row.geometry.coords[0] == POS[row.u] and row.geometry.coords[-1] == POS[row.v]
        assert row.geometry.length == 3.0

    def test_chain_with_reversed_segments(self):
        # stored orientation alternates: 1->2, 3->2, 3->4
        df = simplify_undirected_as_dataframe(frame([(1, 2, 'a'), (3, 2, 'a'), (3, 4, 'a')]))
        row = df.iloc[0]
        assert list(row.path) in ([1, 2, 3, 4], [4, 3, 2, 1])
        expected = [POS[n] for n in row.path]
        assert list(row.geometry.coords) == expected

    def test_ring(self):
        df = simplify_undirected_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 4, 'a'), (4, 1, 'a')]))
        assert len(df) == 1
        assert paths(df) in ([(1, 2, 3, 4, 1)], [(1, 4, 3, 2, 1)])
        assert df.u.iloc[0] == df.v.iloc[0]

    def test_highway_change(self):
        df = simplify_undirected_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'b'), (3, 4, 'a')]))
        assert paths(df) == [(1, 2), (2, 3), (3, 4)]

    def test_ring_highway_change(self):
        df = simplify_undirected_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'a'), (3, 4, ''), (4, 1, 'a')]))
        assert sorted(tuple(sorted(p)) for p in df.path) == [(1, 2, 3, 4), (3, 4)]
        assert len(df) == 2

    def test_complicated(self):
        df = simplify_undirected_as_dataframe(frame([
            (1, 2, 'a'), (2, 3, 'a'), (3, 4, 'a'), (4, 5, 'p'), (5, 6, 'r'), (6, 7, 'r'), (7, 5, 'r'),
            (4, 8, 'f'), (8, 9, 'f'), (9, 1, 'f')]))
        assert len(df) == 4
        highways = {frozenset(p): h for p, h in zip(df.path.map(tuple), df.highway)}
        assert highways[frozenset({1, 2, 3, 4})] == 'a'
        assert highways[frozenset({4, 5})] == 'p'
        assert highways[frozenset({4, 8, 9, 1})] == 'f'
        assert highways[frozenset({5, 6, 7})] == 'r'
        lollipop = df[df.highway == 'r'].iloc[0]
        assert lollipop.u == lollipop.v == 5

    def test_grid_is_unchanged(self, grid_edges):
        df = simplify_undirected_as_dataframe(grid_edges)
        # corner nodes have degree 2 with distinct neighbours -> merged
        assert len(df) == 24 - 4
        assert df.length.sum() == pytest.approx(2400.0)

    def test_merge_on_none_merges_everything(self):
        df = simplify_undirected_as_dataframe(frame([(1, 2, 'a'), (2, 3, 'b')]), merge_on=None)
        assert paths(df) == [(1, 2, 3)] or paths(df) == [(3, 2, 1)]

    def test_merge_on_several_columns_and_missing_column(self):
        edges = frame([(1, 2, 'a'), (2, 3, 'a')])
        edges.loc[edges.index[1], 'lanes'] = 4
        assert len(simplify_undirected_as_dataframe(edges, merge_on=('highway', 'lanes'))) == 2
        assert len(simplify_undirected_as_dataframe(edges, merge_on=('highway', 'not_a_column'))) == 1

    def test_nan_attributes_compare_equal(self):
        edges = frame([(1, 2, 'a'), (2, 3, 'a')])
        edges['highway'] = None
        assert len(simplify_undirected_as_dataframe(edges)) == 1

    def test_parallel_edges_and_self_loops(self):
        # 1 = 2 double edge: node 2 has the same neighbour twice -> kept
        df = simplify_undirected_as_dataframe(frame([(1, 2, 'a'), (2, 1, 'a'), (3, 3, 'a'), (3, 4, 'a')]))
        assert len(df) == 4

    def test_input_not_mutated(self):
        edges = frame([(1, 2, 'a'), (2, 3, 'a')])
        before = edges.copy()
        simplify_undirected_as_dataframe(edges)
        simplify_directed_as_dataframe(edges)
        pd.testing.assert_frame_equal(edges, before)
        assert edges.index.name == 'osm_id'

    def test_unnamed_index_and_resimplification(self, make_edges):
        edges = make_edges([(1, 2, [(0, 0), (1, 0)]), (2, 3, [(1, 0), (2, 0)])]).reset_index(drop=True)
        once = simplify_undirected_as_dataframe(edges)
        twice = simplify_undirected_as_dataframe(once)
        assert len(once) == len(twice) == 1
        assert 'index' not in once.columns and 'edge_id' not in twice.columns

    def test_empty(self, grid_edges):
        df = simplify_undirected_as_dataframe(grid_edges.iloc[0:0])
        assert len(df) == 0 and 'path' in df.columns
        assert len(simplify_directed_as_dataframe(grid_edges.iloc[0:0])) == 0

    def test_requires_u_v(self, grid_edges):
        with pytest.raises(ValueError):
            simplify_undirected_as_dataframe(grid_edges.drop(columns='v'))


def test_dispatch(grid_edges, directed_grid_edges):
    assert len(simplify(grid_edges)) == 20
    assert len(simplify(directed_grid_edges, directed=True)) == 40
