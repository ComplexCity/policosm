"""
Shared fixtures for the policosm test-suite.

Synthetic networks use EPSG:2154 (Lambert-93, metres) so that lengths are
exact and easy to reason about.  ``make_edges`` builds an edge table with the
same columns as :class:`policosm.classes.roads.Roads` produces.
"""

from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import LineString

DATA_DIR = Path(__file__).parent / "data"
CRS = "EPSG:2154"

DEFAULT_ATTRIBUTES = {
    "highway": "residential",
    "one_way": False,
    "level": 3,
    "lanes": 2,
    "width": 6.0,
    "bicycle": True,
    "bicycle_safety": 1,
    "foot": True,
    "foot_safety": 1,
    "max_speed": 30,
    "motorcar": True,
}


def _make_edges(segments, crs=CRS, **overrides):
    """
    Build an edge table.

    ``segments`` is a list of ``(u, v, coords)`` or ``(u, v, coords, attrs)``
    where ``coords`` is a list of (x, y) tuples going from u to v and ``attrs``
    a dict overriding the default attributes for that edge.
    """
    rows = []
    for i, segment in enumerate(segments):
        u, v, coords = segment[:3]
        attrs = dict(DEFAULT_ATTRIBUTES)
        attrs.update(overrides)
        if len(segment) > 3:
            attrs.update(segment[3])
        rows.append({"osm_id": f"{i}", "u": u, "v": v, **attrs, "geometry": LineString(coords)})
    gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs=crs)
    gdf.index.name = "edge_id"
    return gdf


def _grid_coords(n, spacing):
    return {1000 + i * n + j: (j * spacing, i * spacing) for i in range(n) for j in range(n)}


def _make_grid(n=4, spacing=100.0, directed=False, crs=CRS, **overrides):
    """n x n square grid; node id = 1000 + row * n + col at (col*spacing, row*spacing)."""
    coords = _grid_coords(n, spacing)
    segments = []
    for i in range(n):
        for j in range(n):
            a = 1000 + i * n + j
            if j + 1 < n:
                b = a + 1
                segments.append((a, b, [coords[a], coords[b]]))
            if i + 1 < n:
                b = a + n
                segments.append((a, b, [coords[a], coords[b]]))
    if directed:
        segments = segments + [(v, u, list(reversed(c))) for u, v, c in segments]
    return _make_edges(segments, crs=crs, **overrides)


@pytest.fixture
def make_edges():
    return _make_edges


@pytest.fixture
def make_grid():
    return _make_grid


@pytest.fixture
def grid_edges():
    """Undirected 4x4 grid, 100 m blocks: 16 nodes, 24 edges, 2400 m of streets."""
    return _make_grid(4, 100.0)


@pytest.fixture
def directed_grid_edges():
    """Same grid as ``grid_edges`` with both arcs u->v and v->u (48 rows)."""
    return _make_grid(4, 100.0, directed=True)


@pytest.fixture
def data_dir():
    return DATA_DIR
