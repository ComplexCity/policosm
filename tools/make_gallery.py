"""
Build the function gallery of the documentation.

Every figure is produced by calling the policosm function it illustrates on a small synthetic input built here
(a jittered toy street grid in Lambert-93, a few buildings, facilities, parks and a tiny OSM file written on the
fly).  Nothing is downloaded.

Run from the repository root::

    PYTHONPATH=$PWD .venv/bin/python tools/make_gallery.py            # every figure
    PYTHONPATH=$PWD .venv/bin/python tools/make_gallery.py isochrone  # figures whose name contains "isochrone"

Output: ``docs/_static/gallery/<module>.<function>.svg`` and ``docs/_static/gallery/index.json``.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
import tempfile
import traceback
import warnings
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import geopandas as gpd  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.collections import LineCollection  # noqa: E402
from matplotlib.patches import FancyArrowPatch, Wedge  # noqa: E402
from pyproj import Transformer  # noqa: E402
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, box  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "_static" / "gallery"
CRS = "EPSG:2154"
X0, Y0 = 842000.0, 6519000.0  # Lyon, Lambert-93

ACCENT = "#1f77b4"
SECOND = "#ff7f0e"
STREET = "#b4b4b4"
DARK = "#444444"
CMAP = "viridis"

plt.rcParams.update({
    "svg.fonttype": "none",
    "svg.hashsalt": "policosm-gallery",
    "font.size": 7,
    "font.family": "DejaVu Sans",
    "figure.facecolor": "white",
    "savefig.facecolor": "white",
    "axes.titlesize": 7,
    "axes.titlecolor": DARK,
    "axes.titlepad": 3,
})
logging.disable(logging.WARNING)
warnings.filterwarnings("ignore")


# ---------------------------------------------------------------------------------------------- test helpers
def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_conftest = _load("policosm_gallery_conftest", ROOT / "tests" / "conftest.py")
_osm_xml = _load("policosm_gallery_osm_xml", ROOT / "tests" / "osm_xml.py")
make_edges = _conftest._make_edges  # (u, v, coords[, attrs]) rows with the columns of Roads
make_grid = _conftest._make_grid
write_osm = _osm_xml.write_osm


# ---------------------------------------------------------------------------------------------- toy data
N, S = 6, 100.0  # 6 x 6 intersections, 100 m blocks
_rng = np.random.default_rng(7)
_JITTER = _rng.uniform(-14, 14, size=(N * N, 2))


def nid(i, j):
    return 1000 + i * N + j


NODE_XY = {nid(i, j): (X0 + j * S + _JITTER[i * N + j, 0], Y0 + i * S + _JITTER[i * N + j, 1])
           for i in range(N) for j in range(N)}

PRIMARY = {"highway": "primary", "level": 6, "max_speed": 50, "lanes": 2, "width": 9.0}
SECONDARY = {"highway": "secondary", "level": 5, "max_speed": 50}
FOOTWAY = {"highway": "footway", "level": 2, "motorcar": False, "max_speed": -1, "bicycle": False, "lanes": 1,
           "width": 2.0}
CYCLEWAY = {"highway": "cycleway", "level": 2, "motorcar": False, "foot": False, "max_speed": -1, "lanes": 1}
MISSING = {(nid(4, 1), nid(4, 2)), (nid(1, 4), nid(2, 4)), (nid(0, 5), nid(1, 5))}


def toy_segments():
    """Street segments of the toy town: a jittered 6 x 6 grid, a primary avenue, a secondary street, footways."""
    segs = []
    for i in range(N):
        for j in range(N):
            a = nid(i, j)
            if j + 1 < N and (a, a + 1) not in MISSING:
                attrs = PRIMARY if i == 2 else {}
                segs.append((a, a + 1, [NODE_XY[a], NODE_XY[a + 1]], attrs))
            if i + 1 < N and (a, a + N) not in MISSING:
                attrs = SECONDARY if j == 3 else ({**CYCLEWAY} if j == 0 and i < 2 else {})
                segs.append((a, a + N, [NODE_XY[a], NODE_XY[a + N]], attrs))
    # two diagonal footways crossing a square
    segs.append((nid(3, 1), nid(4, 2), [NODE_XY[nid(3, 1)], NODE_XY[nid(4, 2)]], FOOTWAY))
    segs.append((nid(4, 1), nid(3, 2), [NODE_XY[nid(4, 1)], NODE_XY[nid(3, 2)]], FOOTWAY))
    return segs


def toy_edges():
    edges = make_edges(toy_segments(), crs=CRS)
    # crossing footways: put a node where they cross so the network is planar
    return _split_crossing(edges)


def _split_crossing(edges):
    foot = edges[edges.highway == "footway"]
    if len(foot) != 2:
        return edges
    a, b = foot.geometry.iloc[0], foot.geometry.iloc[1]
    x = a.intersection(b)
    if x.is_empty:
        return edges
    rows = []
    for idx, row in edges.iterrows():
        if row.highway != "footway":
            rows.append(row)
            continue
        p0, p1 = row.geometry.coords[0], row.geometry.coords[-1]
        for u, v, coords in ((row.u, 9000, [p0, (x.x, x.y)]), (9000, row.v, [(x.x, x.y), p1])):
            r = row.copy()
            r["u"], r["v"], r["geometry"] = u, v, LineString(coords)
            rows.append(r)
    out = gpd.GeoDataFrame(rows, geometry="geometry", crs=edges.crs).reset_index(drop=True)
    out.index.name = "edge_id"
    out["osm_id"] = [str(i) for i in range(len(out))]
    return out


def node_table(edges):
    from policosm.geoNetworks.convert import nodes_from_edges
    return nodes_from_edges(edges)


def toy_buildings(seed=3, per_block=3):
    """Small rectangles inside the blocks of the toy town (skipping the park block)."""
    rng = np.random.default_rng(seed)
    polys = []
    for i in range(N - 1):
        for j in range(N - 1):
            if (i, j) in {(3, 1), (4, 4)}:
                continue
            for _ in range(per_block):
                cx = X0 + j * S + rng.uniform(25, 75)
                cy = Y0 + i * S + rng.uniform(25, 75)
                w, h = rng.uniform(10, 20, 2)
                polys.append(box(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))
    return gpd.GeoDataFrame(geometry=polys, crs=CRS)


FACILITIES = [  # (x, y) offsets in the town, category
    (60, 230, "food"), (330, 215, "food"), (420, 180, "food"),
    (150, 40, "education"), (360, 440, "education"),
    (240, 300, "health"), (480, 260, "health"),
    (140, 360, "parks"), (450, 420, "parks"),
    (260, 120, "sport"),
]


def toy_facilities():
    return gpd.GeoDataFrame({"category": [c for *_, c in FACILITIES]},
                            geometry=[Point(X0 + x, Y0 + y) for x, y, _ in FACILITIES], crs=CRS)


# ---------------------------------------------------------------------------------------------- toy OSM file
_TO_LONLAT = Transformer.from_crs(CRS, 4326, always_xy=True)


def lonlat(x, y):
    lon, lat = _TO_LONLAT.transform(x, y)
    return round(lon, 7), round(lat, 7)


def toy_osm(path: Path) -> Path:
    """Write the toy town as an OSM XML file: streets, buildings, green spaces, facilities, two communes, a tram."""
    nodes, ways = {}, []
    for k, (x, y) in NODE_XY.items():
        nodes[k] = lonlat(x, y)
    wid = 100
    # streets: one way per row and per column, split where an edge is missing
    def add_way(refs, tags):
        nonlocal wid
        ways.append((wid, refs, tags))
        wid += 1
    for i in range(N):
        refs = [nid(i, 0)]
        for j in range(1, N):
            if (nid(i, j - 1), nid(i, j)) in MISSING:
                add_way(refs, _row_tags(i))
                refs = [nid(i, j)]
            else:
                refs.append(nid(i, j))
        add_way(refs, _row_tags(i))
    for j in range(N):
        refs = [nid(0, j)]
        for i in range(1, N):
            if (nid(i - 1, j), nid(i, j)) in MISSING:
                add_way(refs, _col_tags(j))
                refs = [nid(i, j)]
            else:
                refs.append(nid(i, j))
        if j == 0:  # a cycleway on the first two blocks, then a residential street
            add_way(refs[:3], {"highway": "cycleway"})
            add_way(refs[2:], {"highway": "residential"})
        else:
            add_way(refs, _col_tags(j))
    # crossing footways in the square
    cx = 2 * 9000
    p = np.mean([NODE_XY[nid(3, 1)], NODE_XY[nid(4, 2)], NODE_XY[nid(4, 1)], NODE_XY[nid(3, 2)]], axis=0)
    nodes[cx] = lonlat(*p)
    add_way([nid(3, 1), cx, nid(4, 2)], {"highway": "footway"})
    add_way([nid(4, 1), cx, nid(3, 2)], {"highway": "footway"})

    # buildings
    nxt = 20000
    def ring(poly, tags):
        nonlocal nxt
        refs = []
        for x, y in list(poly.exterior.coords)[:-1]:
            nodes[nxt] = lonlat(x, y)
            refs.append(nxt)
            nxt += 1
        add_way(refs + [refs[0]], tags)
    for poly in toy_buildings(per_block=2).geometry:
        ring(poly, {"building": "yes"})
    # green spaces: a park, a wood, a meadow, a hedge, a tree row and single trees
    ring(box(X0 + 108, Y0 + 308, X0 + 192, Y0 + 392), {"leisure": "park", "name": "Square"})
    ring(box(X0 + 410, Y0 + 410, X0 + 490, Y0 + 490), {"natural": "wood"})
    ring(box(X0 + 15, Y0 + 15, X0 + 85, Y0 + 60), {"landuse": "meadow"})
    hedge = [(X0 + 210, Y0 + 15), (X0 + 290, Y0 + 15)]
    tree_row = [(X0 + 310, Y0 + 110 + k * 20) for k in range(5)]
    for kind, pts in (("hedge", hedge), ("tree_row", tree_row)):
        refs = []
        for x, y in pts:
            nodes[nxt] = lonlat(x, y)
            refs.append(nxt)
            nxt += 1
        add_way(refs, {"barrier": "hedge"} if kind == "hedge" else {"natural": "tree_row"})
    for k in range(9):
        x, y = X0 + 20 + k * 55, Y0 + 210
        nodes[nxt] = (*lonlat(x, y), {"natural": "tree"})
        nxt += 1
    # facilities
    tags = {"food": {"shop": "bakery"}, "education": {"amenity": "school"}, "health": {"amenity": "pharmacy"},
            "parks": {"leisure": "playground"}, "sport": {"leisure": "sports_centre"}}
    for x, y, category in FACILITIES:
        nodes[nxt] = (*lonlat(X0 + x, Y0 + y), tags[category])
        nxt += 1
    # two communes split along x = 250 m
    for name, (a, b) in (("West", (-40, 250)), ("East", (250, 540))):
        ring(box(X0 + a, Y0 - 40, X0 + b, Y0 + 540),
             {"boundary": "administrative", "admin_level": "8", "name": name})
    # a tram line along the primary avenue (row 2), with three stops
    relations = []
    tram_way = 900
    ways.append((tram_way, [nid(2, j) for j in range(N)], {"railway": "tram"}))
    members = [("node", nid(2, j), "stop") for j in (0, 3, 5)] + [("way", tram_way, "")]
    relations.append((50, members, {"type": "route", "route": "tram", "name": "T1"}))
    return write_osm(path, nodes=nodes, ways=ways, relations=relations)


def _row_tags(i):
    if i == 2:
        return {"highway": "primary"}
    if i == N - 1:
        return {"highway": "trunk", "foot": "no", "bicycle": "no"}
    return {"highway": "residential"}


def _col_tags(j):
    if j == 3:
        return {"highway": "secondary"}
    if j == 5:
        return {"highway": "pedestrian"}
    return {"highway": "residential"}


# ---------------------------------------------------------------------------------------------- drawing helpers
def _parts(geom):
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, (MultiLineString, MultiPolygon)) or geom.geom_type == "GeometryCollection":
        return [p for g in geom.geoms for p in _parts(g)]
    return [geom]


def lines(ax, geoms, color=STREET, lw=0.8, values=None, cmap=CMAP, vmin=None, vmax=None, zorder=1, **kw):
    segs, vals = [], []
    values = [None] * len(geoms) if values is None else list(values)
    for g, val in zip(geoms, values):
        for part in _parts(g):
            segs.append(np.asarray(part.coords)[:, :2])
            vals.append(val)
    lc = LineCollection(segs, linewidths=lw, capstyle="round", joinstyle="round", zorder=zorder, **kw)
    if values[0] is not None:
        lc.set_array(np.asarray(vals, dtype=float))
        lc.set_cmap(cmap)
        lc.set_clim(vmin if vmin is not None else np.nanmin(vals), vmax if vmax is not None else np.nanmax(vals))
    else:
        lc.set_color(color)
    ax.add_collection(lc)
    return lc


def polys(ax, geoms, fc=ACCENT, ec="none", lw=0.5, alpha=1.0, zorder=2, values=None, cmap=CMAP, vmin=None,
          vmax=None):
    patches, vals = [], []
    values = [None] * len(geoms) if values is None else list(values)
    for g, val in zip(geoms, values):
        for part in _parts(g):
            if part.geom_type != "Polygon":
                continue
            patches.append(np.asarray(part.exterior.coords)[:, :2])
            vals.append(val)
    from matplotlib.collections import PolyCollection
    pc = PolyCollection(patches, edgecolors=ec, linewidths=lw, alpha=alpha, zorder=zorder)
    if values[0] is not None:
        pc.set_array(np.asarray(vals, dtype=float))
        pc.set_cmap(cmap)
        pc.set_clim(vmin if vmin is not None else min(vals), vmax if vmax is not None else max(vals))
    else:
        pc.set_facecolor(fc)
    ax.add_collection(pc)
    return pc


def holes_polys(ax, geoms, fc=ACCENT, alpha=0.3, zorder=0, ec="none", lw=0.6):
    """Draw polygons with their holes (gpd plot handles interiors)."""
    gpd.GeoSeries(list(geoms)).plot(ax=ax, color=fc, alpha=alpha, zorder=zorder, edgecolor=ec, linewidth=lw)


def points(ax, xy, color=ACCENT, s=10, zorder=4, marker="o", ec="white", lw=0.4, **kw):
    xy = np.asarray([(p.x, p.y) for p in xy] if len(xy) and hasattr(list(xy)[0], "x") else xy)
    if len(xy) == 0:
        return None
    return ax.scatter(xy[:, 0], xy[:, 1], s=s, c=color, zorder=zorder, marker=marker, edgecolors=ec,
                      linewidths=lw, **kw)


def frame(ax, geoms=None, bounds=None, pad=12):
    if bounds is None:
        bounds = gpd.GeoSeries(list(geoms)).total_bounds
    minx, miny, maxx, maxy = bounds
    ax.set_xlim(minx - pad, maxx + pad)
    ax.set_ylim(miny - pad, maxy + pad)
    ax.set_aspect("equal")
    ax.set_axis_off()


def single(size=3.0):
    fig, ax = plt.subplots(figsize=(size, size))
    ax.set_axis_off()
    return fig, ax


def before_after(left="before", right="after", height=1.75):
    fig = plt.figure(figsize=(3.6, height))
    gs = fig.add_gridspec(1, 3, width_ratios=[1, 0.16, 1], wspace=0.02)
    a, m, b = fig.add_subplot(gs[0]), fig.add_subplot(gs[1]), fig.add_subplot(gs[2])
    for ax in (a, m, b):
        ax.set_axis_off()
    m.add_patch(FancyArrowPatch((0.1, 0.5), (0.9, 0.5), transform=m.transAxes, arrowstyle="-|>",
                                mutation_scale=9, color="#666666", lw=1.0))
    if left:
        a.set_title(left, y=1.0)
    if right:
        b.set_title(right, y=1.0)
    return fig, a, b


def panels(n, titles, size=1.35):
    fig, axes = plt.subplots(1, n, figsize=(size * n, size + 0.25))
    for ax, title in zip(axes, titles):
        ax.set_axis_off()
        ax.set_title(title, y=1.0)
    return fig, axes


def colorbar(fig, mappable, ax, label=None, ticks=None):
    cb = fig.colorbar(mappable, ax=ax, fraction=0.04, pad=0.01, shrink=0.6, ticks=ticks)
    cb.outline.set_visible(False)
    cb.ax.tick_params(labelsize=6, length=2, width=0.5, colors=DARK)
    if label:
        cb.set_label(label, fontsize=6, color=DARK)
    return cb


def save(fig, name):
    path = OUT / f"{name}.svg"
    fig.savefig(path, format="svg", bbox_inches="tight", pad_inches=0.03, metadata={"Date": None})
    plt.close(fig)
    return path


# ---------------------------------------------------------------------------------------------- registry
FIGURES = []


def figure(name, function, title, caption):
    def deco(fn):
        FIGURES.append({"name": name, "function": function, "title": title, "caption": caption, "draw": fn})
        return fn
    return deco


_CACHE = {}


def osm_file():
    if "osm" not in _CACHE:
        tmp = Path(tempfile.mkdtemp(prefix="policosm-gallery-"))
        _CACHE["osm"] = toy_osm(tmp / "toy-town.osm")
    return _CACHE["osm"]


def edges_():
    if "edges" not in _CACHE:
        _CACHE["edges"] = toy_edges()
    return _CACHE["edges"].copy()


def timed_(speed=1.0):
    from policosm.geoNetworks.travel_time import add_travel_time
    return add_travel_time(edges_(), mode="foot", speed_m_s=speed)


def town_bounds(pad=0):
    return (X0 - 20 - pad, Y0 - 20 - pad, X0 + 520 + pad, Y0 + 520 + pad)


# ============================================================================================== extractors
@figure("extractors.roads_network", "policosm.extractors.roads.roads_network", "Road network by mode",
        "Edges of a toy OSM file usable on foot, by bicycle and by car (blue), the others in grey.")
def _():
    from policosm.extractors.roads import roads_network
    edges, _nodes = roads_network(osm_file(), epsg=2154, country_iso3="fra")
    fig, axes = panels(3, ["foot", "bicycle", "car"])
    for ax, mode in zip(axes, ["foot", "bicycle", "motorcar"]):
        ok = edges[mode].astype(float) > 0
        lines(ax, edges.geometry[~ok], color="#d6d6d6", lw=0.7)
        lines(ax, edges.geometry[ok], color=ACCENT, lw=1.0)
        frame(ax, edges.geometry, pad=8)
    return fig


@figure("extractors.buildings_polygons", "policosm.extractors.buildings.buildings_polygons", "Building footprints",
        "Building polygons read from a toy OSM file, drawn over its streets.")
def _():
    from policosm.extractors.buildings import buildings_polygons
    from policosm.extractors.roads import roads_network
    edges, _ = roads_network(osm_file(), epsg=2154)
    buildings = buildings_polygons(osm_file(), epsg=2154)
    fig, ax = single()
    lines(ax, edges.geometry, lw=0.7)
    polys(ax, buildings.geometry, fc=ACCENT)
    frame(ax, edges.geometry)
    return fig


@figure("extractors.green_spaces", "policosm.extractors.green_spaces.green_spaces", "Green spaces",
        "Parks, woods and meadows (polygons), hedges and tree rows (lines) and single trees (points), "
        "coloured by category.")
def _():
    from policosm.extractors.green_spaces import green_spaces
    from policosm.extractors.roads import roads_network
    edges, _ = roads_network(osm_file(), epsg=2154)
    green = green_spaces(osm_file(), epsg=2154)
    cats = sorted(green.category.unique())
    colors = dict(zip(cats, plt.get_cmap(CMAP)(np.linspace(0.15, 0.9, len(cats)))))
    fig, ax = single()
    lines(ax, edges.geometry, lw=0.7)
    for cat in cats:
        sub = green[green.category == cat]
        kinds = sub.geometry.geom_type
        poly = sub[kinds.isin(["Polygon", "MultiPolygon"])]
        line = sub[kinds.isin(["LineString", "MultiLineString"])]
        pts = sub[kinds == "Point"]
        if len(poly):
            polys(ax, poly.geometry, fc=colors[cat], alpha=0.75)
        if len(line):
            lines(ax, line.geometry, color=colors[cat], lw=2.0, zorder=3)
        if len(pts):
            points(ax, pts.geometry, color=[colors[cat]], s=14)
        ax.plot([], [], marker="s", ls="none", color=colors[cat], label=cat.replace("_", " "), ms=5)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 0.0), ncol=min(len(cats), 4), frameon=False, fontsize=6,
              handletextpad=0.2, columnspacing=0.8)
    frame(ax, edges.geometry)
    return fig


@figure("extractors.facilities", "policosm.extractors.pois.facilities", "Facilities by category",
        "Points of interest of a toy OSM file with their category.")
def _():
    from policosm.extractors.pois import facilities
    from policosm.extractors.roads import roads_network
    edges, _ = roads_network(osm_file(), epsg=2154)
    pois = facilities(osm_file(), epsg=2154)
    cats = sorted(pois.category.unique())
    colors = dict(zip(cats, plt.get_cmap(CMAP)(np.linspace(0.0, 0.9, len(cats)))))
    fig, ax = single()
    lines(ax, edges.geometry, lw=0.7)
    for cat in cats:
        sub = pois[pois.category == cat]
        points(ax, sub.geometry, color=[colors[cat]], s=22, label=cat)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 0.0), ncol=len(cats), frameon=False, fontsize=6,
              handletextpad=0.1, columnspacing=0.6)
    frame(ax, edges.geometry)
    return fig


@figure("extractors.admin_boundaries", "policosm.extractors.transportation.admin_boundaries",
        "Administrative boundaries", "Two communes (admin_level 8) read from a toy OSM file.")
def _():
    from policosm.extractors.roads import roads_network
    from policosm.extractors.transportation import admin_boundaries
    edges, _ = roads_network(osm_file(), epsg=2154)
    communes = admin_boundaries(osm_file(), epsg=2154)
    fig, ax = single()
    polys(ax, communes.geometry, values=np.arange(len(communes)), cmap="Blues", vmin=-1.5, vmax=2.5, ec="white",
          lw=1.5, alpha=0.8, zorder=0)
    lines(ax, edges.geometry, lw=0.6, color="#ffffff", zorder=1)
    for name, geom in zip(communes["name"], communes.geometry):
        c = geom.representative_point()
        ax.text(c.x, c.y, name, ha="center", va="center", fontsize=8, color=DARK, zorder=3)
    frame(ax, communes.geometry, pad=4)
    return fig


@figure("extractors.transit_network", "policosm.extractors.transportation.transit_network", "Transit routes",
        "A tram route relation of a toy OSM file: its stops (orange) and the stop-to-stop transit edges (blue).")
def _():
    from policosm.extractors.roads import roads_network
    from policosm.extractors.transportation import transit_network
    edges, _ = roads_network(osm_file(), epsg=2154)
    routes, stops, transit = transit_network(str(osm_file()), modes=("tram",), epsg=2154)
    fig, ax = single()
    lines(ax, edges.geometry, lw=0.7)
    lines(ax, transit.geometry, color=ACCENT, lw=2.2, zorder=3)
    points(ax, stops.geometry, color=SECOND, s=30, zorder=5)
    frame(ax, edges.geometry)
    return fig


# ============================================================================================== cleaning
def _islands():
    base = edges_()
    extra = make_edges([
        (1, 2, [(X0 + 560, Y0 + 120), (X0 + 600, Y0 + 170)]),
        (2, 3, [(X0 + 600, Y0 + 170), (X0 + 640, Y0 + 140)]),
        (4, 5, [(X0 + 220, Y0 + 570), (X0 + 300, Y0 + 590)]),
    ], crs=CRS)
    out = pd.concat([base, extra], ignore_index=True)
    out.index.name = "edge_id"
    return gpd.GeoDataFrame(out, geometry="geometry", crs=CRS)


@figure("geoNetworks.clean.clean_network", "policosm.geoNetworks.clean.clean_network", "Clean a network",
        "A self-loop and two disconnected islands (orange) are removed: only the largest component is kept.")
def _():
    from policosm.geoNetworks.clean import clean_network
    edges = _islands()
    loop = make_edges([(nid(1, 1), nid(1, 1), [NODE_XY[nid(1, 1)], (NODE_XY[nid(1, 1)][0] + 30,
                                                                    NODE_XY[nid(1, 1)][1] + 25),
                                                 (NODE_XY[nid(1, 1)][0] + 40, NODE_XY[nid(1, 1)][1] - 5),
                                                 NODE_XY[nid(1, 1)]])], crs=CRS)
    edges = gpd.GeoDataFrame(pd.concat([edges, loop], ignore_index=True), geometry="geometry", crs=CRS)
    out = clean_network(edges, keep_largest_component=True)
    removed = edges.loc[~edges.geometry.apply(lambda g: any(g.equals(h) for h in out.geometry))]
    fig, a, b = before_after()
    lines(a, edges.geometry, color=STREET)
    lines(a, removed.geometry, color=SECOND, lw=1.4, zorder=3)
    lines(b, out.geometry, color=STREET)
    for ax in (a, b):
        frame(ax, edges.geometry)
    return fig


def _chain_network():
    """Streets digitised with many intermediate nodes (degree 2)."""
    segs, k = [], 1
    rng = np.random.default_rng(1)
    for i in range(3):
        y = Y0 + i * 120
        xs = np.linspace(X0, X0 + 360, 7)
        pts = [(x, y + (rng.uniform(-6, 6) if 0 < n < 6 else 0)) for n, x in enumerate(xs)]
        for n in range(6):
            u = 100 * i + n
            segs.append((u, u + 1, [pts[n], pts[n + 1]]))
        k += 1
    for c, x in enumerate((X0, X0 + 180, X0 + 360)):
        for i in range(2):
            u, v = 100 * i + (0 if c == 0 else 3 if c == 1 else 6), 100 * (i + 1) + (0 if c == 0 else 3 if c == 1 else 6)
            y0, y1 = Y0 + i * 120, Y0 + (i + 1) * 120
            mid = 1000 + 10 * c + i
            segs.append((u, mid, [(x, y0), (x + 5, (y0 + y1) / 2)]))
            segs.append((mid, v, [(x + 5, (y0 + y1) / 2), (x, y1)]))
    for k, (u, (x, y), (dx, dy)) in enumerate(((0, (X0, Y0), (-30, -30)), (6, (X0 + 360, Y0), (30, -30)),
                                                (200, (X0, Y0 + 240), (-30, 30)),
                                                (206, (X0 + 360, Y0 + 240), (30, 30)))):
        segs.append((u, 5000 + k, [(x, y), (x + dx, y + dy)]))
    return make_edges(segs, crs=CRS)


def _node_points(edges):
    nodes = node_table(edges)
    return nodes.geometry


@figure("geoNetworks.simplify.simplify", "policosm.geoNetworks.simplify.simplify", "Simplify a network",
        "Chains of degree-2 nodes are merged: only intersections and dead ends remain as nodes.")
def _():
    from policosm.geoNetworks.simplify import simplify
    edges = _chain_network()
    out = simplify(edges)
    fig, a, b = before_after(f"{len(_node_points(edges))} nodes", f"{len(_node_points(out))} nodes")
    for ax, e in ((a, edges), (b, out)):
        lines(ax, e.geometry, color=STREET, lw=0.9)
        points(ax, _node_points(e), color=ACCENT, s=7, lw=0.3)
        frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.simplify_rdp.simplify_geometries", "policosm.geoNetworks.simplify_rdp.simplify_geometries",
        "Simplify geometries", "Douglas-Peucker simplification of every edge geometry: fewer vertices, same "
        "end nodes.")
def _():
    from policosm.geoNetworks.simplify_rdp import simplify_geometries
    t = np.linspace(0, 1, 40)
    segs = []
    for k in range(3):
        xs = X0 + 300 * t
        ys = Y0 + k * 90 + 25 * np.sin(2 * np.pi * (t * (1.2 + 0.4 * k))) + np.random.default_rng(k).normal(0, 3, 40)
        ys[0], ys[-1] = Y0 + k * 90, Y0 + k * 90
        segs.append((k, 10 + k, list(zip(xs, ys))))
    edges = make_edges(segs, crs=CRS)
    out = simplify_geometries(edges, tolerance=8)
    fig, a, b = before_after(f"{sum(len(g.coords) for g in edges.geometry)} vertices",
                             f"{sum(len(g.coords) for g in out.geometry)} vertices")
    for ax, e in ((a, edges), (b, out)):
        lines(ax, e.geometry, color=STREET, lw=0.9)
        points(ax, [Point(c) for g in e.geometry for c in g.coords], color=ACCENT, s=4, lw=0)
        frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.preprocessing.extend_lines", "policosm.geoNetworks.preprocessing.extend_lines",
        "Extend dangling lines", "Dead ends that stop just short of a street are prolonged to meet it (orange).")
def _():
    from policosm.geoNetworks.preprocessing import extend_lines
    segs = [
        (1, 2, [(X0, Y0), (X0 + 300, Y0)]),
        (3, 4, [(X0, Y0 + 200), (X0 + 300, Y0 + 200)]),
        (5, 6, [(X0 + 60, Y0 + 14), (X0 + 60, Y0 + 185)]),
        (7, 8, [(X0 + 160, Y0 + 186), (X0 + 166, Y0 + 100)]),
        (9, 10, [(X0 + 250, Y0 + 15), (X0 + 245, Y0 + 120)]),
    ]
    edges = make_edges(segs, crs=CRS)
    out = extend_lines(edges, tolerance=25)
    fig, a, b = before_after()
    lines(a, edges.geometry, color=STREET, lw=1.0)
    ends = [Point(g.coords[i]) for g in edges.geometry[2:] for i in (0, -1)]
    points(a, ends, color=SECOND, s=8)
    original = edges.geometry.union_all().buffer(0.5)
    added = [g.difference(original) for g in out.geometry]
    lines(b, out.geometry, color=STREET, lw=1.0)
    lines(b, [g for g in added if not g.is_empty], color=SECOND, lw=1.8, zorder=3)
    for ax in (a, b):
        frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.preprocessing.consolidate_intersections",
        "policosm.geoNetworks.preprocessing.consolidate_intersections", "Consolidate intersections",
        "Clusters of nearby intersections (a dual carriageway crossing) are merged into single nodes.")
def _():
    from policosm.geoNetworks.preprocessing import consolidate_intersections
    xs = [X0 - 150, X0 - 8, X0 + 8, X0 + 150]
    ys = [Y0 - 150, Y0 - 8, Y0 + 8, Y0 + 150]
    ids = {(i, j): 10 * i + j for i in range(4) for j in range(4)}
    segs = []
    for i in (1, 2):  # two horizontal carriageways
        for j in range(3):
            segs.append((ids[(i, j)], ids[(i, j + 1)], [(xs[j], ys[i]), (xs[j + 1], ys[i])]))
    for j in (1, 2):  # two vertical carriageways
        for i in range(3):
            segs.append((ids[(i, j)], ids[(i + 1, j)], [(xs[j], ys[i]), (xs[j], ys[i + 1])]))
    edges = make_edges(segs, crs=CRS)
    out = consolidate_intersections(edges, tolerance=25)
    fig, a, b = before_after(f"{len(_node_points(edges))} nodes", f"{len(_node_points(out))} nodes")
    for ax, e in ((a, edges), (b, out)):
        lines(ax, e.geometry, color=STREET, lw=0.9)
        nodes = node_table(e)
        deg = pd.concat([e.u, e.v]).value_counts()
        inner = nodes[nodes.index.isin(deg[deg > 1].index)]
        points(ax, inner.geometry, color=ACCENT, s=9)
        frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.components.connect_components", "policosm.geoNetworks.components.connect_components",
        "Connect components", "Disconnected islands are linked to the main component by short virtual "
                              "connectors (orange).")
def _():
    from policosm.geoNetworks.components import connect_components
    edges = _islands()
    out = connect_components(edges)
    new = out.iloc[len(edges):]
    fig, a, b = before_after()
    lines(a, edges.geometry, color=STREET)
    lines(a, edges.geometry.iloc[-3:], color=ACCENT, lw=1.3)
    lines(b, out.geometry.iloc[:len(edges)], color=STREET)
    lines(b, edges.geometry.iloc[-3:], color=ACCENT, lw=1.3)
    lines(b, new.geometry, color=SECOND, lw=1.5, zorder=3)
    for ax in (a, b):
        frame(ax, out.geometry)
    return fig


def _homes():
    rng = np.random.default_rng(11)
    pts = [Point(X0 + rng.uniform(110, 290), Y0 + rng.uniform(110, 290)) for _ in range(9)]
    return gpd.GeoDataFrame(geometry=pts, crs=CRS)


@figure("geoNetworks.add_nodes.connect_points", "policosm.geoNetworks.add_nodes.connect_points",
        "Connect points", "Off-network locations are linked to their nearest street: the edge is split and a "
                          "connector (orange) added.")
def _():
    from policosm.geoNetworks.add_nodes import connect_points
    edges = edges_()
    homes = _homes()
    out, ids = connect_points(edges, homes)
    connectors = out[~out.geometry.apply(lambda g: any(g.within(h.buffer(0.01)) for h in edges.geometry))]
    bounds = (X0 + 80, Y0 + 80, X0 + 320, Y0 + 320)
    fig, a, b = before_after()
    for ax in (a, b):
        lines(ax, edges.geometry, color=STREET)
        frame(ax, bounds=bounds, pad=0)
    points(a, homes.geometry, color=ACCENT, s=14)
    lines(b, connectors.geometry, color=SECOND, lw=1.3, zorder=3)
    points(b, homes.geometry, color=ACCENT, s=14)
    return fig


@figure("geoNetworks.add_nodes.add_nodes", "policosm.geoNetworks.add_nodes.add_nodes", "Add nodes",
        "Points become network nodes: their nearest edges are split at the projected points (orange).")
def _():
    from policosm.geoNetworks.add_nodes import add_nodes
    edges = edges_()
    homes = _homes()
    res = add_nodes(edges, homes.geometry)
    out = res[0] if isinstance(res, tuple) else res
    old = set(edges.u) | set(edges.v)
    nodes = node_table(out)
    new_nodes = nodes[~nodes.index.isin(old)]
    bounds = (X0 + 80, Y0 + 80, X0 + 320, Y0 + 320)
    fig, a, b = before_after()
    for ax in (a, b):
        lines(ax, edges.geometry, color=STREET)
        frame(ax, bounds=bounds, pad=0)
    points(a, homes.geometry, color=ACCENT, s=14)
    lines(b, out.geometry, color=STREET)
    points(b, new_nodes.geometry, color=SECOND, s=10)
    points(b, homes.geometry, color=ACCENT, s=14)
    return fig


@figure("geoNetworks.snap_to_network.NetworkSnapper", "policosm.geoNetworks.snap_to_network.NetworkSnapper",
        "Snap to network", "Each point (blue) is projected on the nearest walkable edge (orange)")
def _():
    from policosm.geoNetworks.snap_to_network import NetworkSnapper
    edges = edges_()
    homes = _homes()
    snapper = NetworkSnapper(edges, mode="foot")
    fig, ax = single()
    lines(ax, edges.geometry, color=STREET)
    for p in homes.geometry:
        *_, projected = snapper.snap(p)
        ax.plot([p.x, projected.x], [p.y, projected.y], color=SECOND, lw=0.9, zorder=3)
        points(ax, [projected], color=SECOND, s=8)
    points(ax, homes.geometry, color=ACCENT, s=16)
    frame(ax, bounds=(X0 + 80, Y0 + 80, X0 + 320, Y0 + 320), pad=0)
    return fig


@figure("geoNetworks.filter.filter_by_mode", "policosm.geoNetworks.filter.filter_by_mode", "Filter by mode",
        "Keeping the edges open to cars drops the footways and cycleways.")
def _():
    from policosm.geoNetworks.filter import filter_by_mode
    edges = edges_()
    out = filter_by_mode(edges, "motorcar")
    dropped = edges.drop(index=out.index)
    fig, a, b = before_after("all edges", "motorcar")
    lines(a, edges.geometry, color=STREET)
    lines(a, dropped.geometry, color=SECOND, lw=1.4, zorder=3)
    lines(b, out.geometry, color=STREET)
    for ax in (a, b):
        frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.layers.combine_layers", "policosm.geoNetworks.layers.combine_layers", "Multi-layer network",
        "A road layer (grey) and a tram layer (blue) stacked in one edge table; transfer nodes in orange.")
def _():
    from policosm.extractors.roads import roads_network
    from policosm.extractors.transportation import transit_network
    from policosm.geoNetworks.layers import combine_layers, transfer_nodes
    roads, _ = roads_network(osm_file(), epsg=2154)
    _routes, _stops, tram = transit_network(str(osm_file()), modes=("tram",), epsg=2154)
    net = combine_layers(roads, tram, layers=["road", "transit"])
    transfers = transfer_nodes(net)
    nodes = node_table(net)
    fig, ax = single()
    lines(ax, net[net.layer == "road"].geometry, color=STREET)
    offset = [g.parallel_offset(9, "left") if g.length else g for g in net[net.layer == "transit"].geometry]
    lines(ax, offset, color=ACCENT, lw=2.0, zorder=3)
    points(ax, nodes.loc[nodes.index.intersection(transfers)].geometry, color=SECOND, s=26, zorder=5)
    frame(ax, net.geometry)
    return fig


# ============================================================================================== travel time
@figure("geoNetworks.travel_time.add_travel_time", "policosm.geoNetworks.travel_time.add_travel_time",
        "Travel time per edge", "Car travel time of every edge from its length and the default speed of its "
                                "road level, shown as speed (km/h): the avenue and the secondary street are faster.")
def _():
    from policosm.geoNetworks.filter import filter_by_mode
    from policosm.geoNetworks.travel_time import add_travel_time
    edges = add_travel_time(filter_by_mode(edges_(), "motorcar"), mode="motorcar")
    fig, ax = single()
    lc = lines(ax, edges.geometry, values=edges.geometry.length / edges.time * 3.6, lw=1.8)
    colorbar(fig, lc, ax, "km/h")
    frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.travel_time.car_travel_time", "policosm.geoNetworks.travel_time.car_travel_time",
        "Car travel time", "Running time plus junction delays, shown as the resulting speed (km/h): "
                           "edges next to traffic signals (orange) are slowed down.")
def _():
    from policosm.geoNetworks.filter import filter_by_mode
    from policosm.geoNetworks.travel_time import car_travel_time
    edges = filter_by_mode(edges_(), "motorcar")
    signals = [nid(2, 3), nid(2, 1), nid(4, 3)]
    out = car_travel_time(edges, controls={n: "traffic_signals" for n in signals})
    fig, ax = single()
    lc = lines(ax, out.geometry, values=out.geometry.length / out.time * 3.6, lw=1.8)
    points(ax, [Point(NODE_XY[n]) for n in signals], color=SECOND, s=22, zorder=5)
    colorbar(fig, lc, ax, "km/h")
    frame(ax, out.geometry)
    return fig


@figure("geoNetworks.travel_time.reachable_nodes", "policosm.geoNetworks.travel_time.reachable_nodes",
        "Reachable nodes", "Walking time from one source (orange) to every node reached within 6 minutes.")
def _():
    from policosm.geoNetworks.travel_time import add_travel_time, reachable_nodes
    edges = add_travel_time(edges_(), mode="foot")
    src = nid(1, 1)
    reached = reachable_nodes(edges, [src], cutoff=360, weight="time")
    if isinstance(reached, pd.DataFrame):
        reached = reached.iloc[:, 0]
    nodes = node_table(edges)
    fig, ax = single()
    lines(ax, edges.geometry, color=STREET)
    sc = points(ax, nodes.loc[reached.index].geometry, color=reached.values, s=22, cmap=CMAP, vmin=0, vmax=360)
    points(ax, [Point(NODE_XY[src])], color=SECOND, s=40, zorder=6)
    colorbar(fig, sc, ax, "seconds")
    frame(ax, edges.geometry)
    return fig


# ============================================================================================== isochrones
@figure("geoNetworks.isochrone.IsochroneCalculator", "policosm.geoNetworks.isochrone.IsochroneCalculator",
        "Isochrone polygon", "Area reachable on foot in 4 minutes from an off-street origin (orange): reached "
                             "streets plus a buffer for the time left.")
def _():
    from policosm.geoNetworks.isochrone import IsochroneCalculator
    edges = edges_()
    calc = IsochroneCalculator(edges, mode="foot", directed=False, max_buffer_m=20)
    origin = Point(X0 + 230, Y0 + 165)
    poly = calc.compute(origin, 240).simplify(1.5)
    reached = calc.reachable_edges(origin, 240)
    fig, ax = single()
    holes_polys(ax, [poly], fc=ACCENT, alpha=0.25, zorder=0)
    lines(ax, edges.geometry, color=STREET)
    lines(ax, [g.intersection(poly) for g in reached.geometry], color=ACCENT, lw=1.4, zorder=2)
    points(ax, [origin], color=SECOND, s=40, zorder=6)
    frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.isochrone.isochrones", "policosm.geoNetworks.isochrone.isochrones", "Nested isochrones",
        "Walking isochrones of 1, 2 and 3 minutes around one origin (orange).")
def _():
    from policosm.geoNetworks.isochrone import isochrones
    edges = edges_()
    origin = Point(X0 + 240, Y0 + 260)
    iso = isochrones(edges, origin, thresholds=(60, 120, 180), mode="foot", directed=False, max_buffer_m=20)
    colors = plt.get_cmap(CMAP)(np.linspace(0.85, 0.2, len(iso)))
    fig, ax = single()
    for (_, row), color in zip(iso.sort_values("threshold", ascending=False).iterrows(), colors[::-1]):
        holes_polys(ax, [row.geometry.simplify(1.5)], fc=color, alpha=1.0, zorder=0)
    lines(ax, edges.geometry, color="#ffffff", lw=0.6, zorder=1, alpha=0.8)
    lines(ax, edges.geometry, color=STREET, lw=0.4, zorder=0.5)
    for t, color in zip(iso.threshold, colors):
        ax.plot([], [], marker="s", ls="none", color=color, ms=5, label=f"{t / 60:g} min")
    points(ax, [origin], color=SECOND, s=40, zorder=6)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 0.0), ncol=3, frameon=False, fontsize=6)
    frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.coverage.isochrone_coverage", "policosm.geoNetworks.coverage.isochrone_coverage",
        "Isochrone coverage", "Heat map of how many of the origins (orange) reach each cell within 3 minutes "
                              "on foot.")
def _():
    from policosm.geoNetworks.coverage import isochrone_coverage
    edges = timed_(1.33)
    origins = [nid(0, 0), nid(1, 4), nid(4, 1), nid(3, 3), nid(5, 5), nid(2, 2)]
    cov = isochrone_coverage(edges, origins, threshold_s=180, weight="time", cell_size=10, buffer=25)
    fig, ax = single()
    im = ax.imshow(np.ma.masked_invalid(cov.grid), origin="lower", extent=cov.extent, cmap=CMAP,
                   interpolation="nearest", vmin=0, zorder=0)
    lines(ax, edges.geometry, color="#ffffff", lw=0.4, zorder=1, alpha=0.6)
    points(ax, [Point(NODE_XY[o]) for o in origins], color=SECOND, s=28, zorder=5)
    colorbar(fig, im, ax, "origins", ticks=range(0, int(np.nanmax(cov.grid)) + 1))
    frame(ax, edges.geometry)
    return fig


# ============================================================================================== proximity
def _linked_facilities():
    from policosm.geoNetworks.add_nodes import connect_points
    edges = timed_(1.33)
    fac = toy_facilities()
    net, ids = connect_points(edges, fac)
    from policosm.geoNetworks.travel_time import add_travel_time
    net = add_travel_time(net, mode="foot", speed_m_s=1.33)
    return edges, net, fac, ids


@figure("geoNetworks.proximity.facility_counts", "policosm.geoNetworks.proximity.facility_counts",
        "Facility counts", "Number of facilities (orange) reachable on foot within 4 minutes from every "
                           "intersection.")
def _():
    from policosm.geoNetworks.proximity import facility_counts
    edges, net, fac, ids = _linked_facilities()
    origins = pd.Series(list(NODE_XY), index=list(NODE_XY))
    counts = facility_counts(net, origins, ids, fac.category, threshold=240, weight="time")
    total = counts.sum(axis=1)
    fig, ax = single()
    lines(ax, edges.geometry, color=STREET)
    sc = points(ax, [Point(NODE_XY[o]) for o in total.index], color=total.values, s=30, cmap=CMAP, vmin=0)
    points(ax, fac.geometry, color=SECOND, s=14, marker="D", zorder=6)
    colorbar(fig, sc, ax, "facilities")
    frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.centrality.betweenness", "policosm.geoNetworks.centrality.betweenness",
        "Edge betweenness", "Share of shortest paths using each street segment (edge betweenness).")
def _():
    from policosm.geoNetworks.centrality import betweenness
    edges = edges_()
    bc = betweenness(edges, mode="edges")
    fig, ax = single()
    lc = lines(ax, edges.geometry, values=bc.reindex(edges.index).values, lw=0.6 + 4 * bc.reindex(edges.index)
               .values / bc.max())
    colorbar(fig, lc, ax)
    frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.centrality.closeness", "policosm.geoNetworks.centrality.closeness", "Closeness centrality",
        "Closeness of every intersection: central nodes are closest on average to all the others.")
def _():
    from policosm.geoNetworks.centrality import closeness
    edges = edges_()
    cc = closeness(edges)
    nodes = node_table(edges).loc[cc.index]
    fig, ax = single()
    lines(ax, edges.geometry, color=STREET)
    sc = points(ax, nodes.geometry, color=cc.values, s=30, cmap=CMAP)
    colorbar(fig, sc, ax, "closeness", ticks=[])
    frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.strokes.COINS", "policosm.geoNetworks.strokes.COINS", "Strokes (COINS)",
        "Segments continuing each other at small angles are merged into strokes, coloured by stroke length.")
def _():
    from policosm.geoNetworks.strokes import COINS
    edges = edges_()
    strokes = COINS(edges, angle_threshold=120).stroke_gdf()
    fig, ax = single()
    lc = lines(ax, strokes.geometry, values=strokes.geometry.length, lw=1.8)
    colorbar(fig, lc, ax, "metres")
    frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.space_syntax.angular_integration", "policosm.geoNetworks.space_syntax.angular_integration",
        "Angular integration", "Normalised angular integration (NAIN) of every segment on the dual graph.")
def _():
    from policosm.geoNetworks.space_syntax import angular_integration
    edges = edges_()
    nain = angular_integration(edges)
    fig, ax = single()
    lc = lines(ax, edges.geometry, values=nain.reindex(edges.index).values, lw=1.8)
    colorbar(fig, lc, ax, "NAIN")
    frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.space_syntax.dual_graph", "policosm.geoNetworks.space_syntax.dual_graph", "Dual graph",
        "Street segments become nodes (blue), linked when they meet; links shaded by deflection angle.")
def _():
    from policosm.geoNetworks.space_syntax import dual_graph
    edges = edges_()
    g = dual_graph(edges)
    fig, ax = single()
    lines(ax, edges.geometry, color="#dddddd", lw=0.7)
    xy = {n: (d["x"], d["y"]) for n, d in g.nodes(data=True)}
    links = [LineString([xy[a], xy[b]]) for a, b in g.edges()]
    angles = [d["angle"] for *_, d in g.edges(data=True)]
    lc = lines(ax, links, values=angles, lw=0.7, cmap=CMAP, vmin=0, vmax=180, zorder=2)
    points(ax, [Point(p) for p in xy.values()], color=ACCENT, s=8, zorder=3)
    colorbar(fig, lc, ax, "angle (°)", ticks=[0, 90, 180])
    frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.metrics.node_degree", "policosm.geoNetworks.metrics.node_degree", "Node degree",
        "Number of streets meeting at every node; dead ends have degree 1.")
def _():
    from policosm.geoNetworks.metrics import node_degree
    edges = edges_()
    deg = node_degree(edges)
    nodes = node_table(edges).loc[deg.index]
    fig, ax = single()
    lines(ax, edges.geometry, color=STREET)
    sc = points(ax, nodes.geometry, color=deg.values, s=30, cmap=CMAP, vmin=1, vmax=deg.max())
    colorbar(fig, sc, ax, "degree", ticks=range(1, int(deg.max()) + 1))
    frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.metrics.orientation_order", "policosm.geoNetworks.metrics.orientation_order",
        "Orientation order", "Street bearing histograms of a grid and of a random network, with their "
                             "orientation order (1: perfect grid).")
def _():
    from policosm.geoFunctions.compass_bearing import edge_bearings
    from policosm.geoNetworks.metrics import orientation_order
    grid = edges_()
    rng = np.random.default_rng(5)
    pts = rng.uniform(0, 500, size=(30, 2))
    from scipy.spatial import Delaunay
    tri = Delaunay(pts)
    pairs = {tuple(sorted((s[a], s[b]))) for s in tri.simplices for a, b in ((0, 1), (1, 2), (0, 2))}
    organic = make_edges([(a, b, [tuple(pts[a] + (X0, Y0)), tuple(pts[b] + (X0, Y0))]) for a, b in pairs], crs=CRS)
    fig, axes = plt.subplots(1, 2, figsize=(3.6, 1.9), subplot_kw={"projection": "polar"},
                             gridspec_kw={"wspace": 0.45})
    for ax, e in zip(axes, (grid, organic)):
        b = np.radians(np.concatenate([edge_bearings(e), (edge_bearings(e) + 180) % 360]))
        hist, bins = np.histogram(b, bins=36, range=(0, 2 * np.pi))
        ax.bar(bins[:-1], hist, width=2 * np.pi / 36, align="edge", color=ACCENT, edgecolor="white", lw=0.3)
        ax.set_theta_zero_location("N")
        ax.set_theta_direction(-1)
        ax.set_xticks([0], ["N"], fontsize=6, color=DARK)
        ax.set_yticks([])
        ax.spines["polar"].set_color("#cccccc")
        ax.spines["polar"].set_linewidth(0.5)
        ax.grid(False)
        ax.set_title(f"order {orientation_order(e):.2f}", pad=8)
    return fig


# ============================================================================================== green exposure
@figure("geoNetworks.green_exposure.street_green_ratio", "policosm.geoNetworks.green_exposure.street_green_ratio",
        "Green ratio along streets",
        "Share of green in a 15 m band on each side of every street (darker: greener), over the green spaces.")
def _():
    from policosm.extractors.green_spaces import green_spaces
    from policosm.extractors.roads import roads_network
    from policosm.geoNetworks.green_exposure import green_polygons, street_green_ratio
    edges, _ = roads_network(osm_file(), epsg=2154, country_iso3="fra")
    green = green_spaces(osm_file(), epsg=2154)
    ratio = street_green_ratio(edges, green, buffer=15)
    fig, ax = single()
    polys(ax, green_polygons(green).values, fc="#9bd39b", alpha=0.6, zorder=0)
    lines(ax, edges.geometry, values=ratio.fillna(0).to_numpy(), cmap="Greens", vmin=-0.1, vmax=0.5, lw=2.0)
    frame(ax, edges.geometry)
    return fig


@figure("geoNetworks.green_exposure.distance_to_green", "policosm.geoNetworks.green_exposure.distance_to_green",
        "Distance to green",
        "Voronoi regions around green spaces, coloured by the distance from the region edge to the green edge.")
def _():
    from policosm.extractors.green_spaces import green_spaces
    from policosm.geoNetworks.green_exposure import distance_to_green, green_polygons
    green = green_spaces(osm_file(), epsg=2154)
    extent = box(*town_bounds())
    regions = distance_to_green(green, extent=extent)
    fig, ax = single()
    polys(ax, regions.geometry.values, values=regions.green_distance.to_numpy(), cmap="YlGn_r", ec="white", lw=0.6,
          zorder=0)
    polys(ax, green_polygons(green).values, fc="#2e7d32", zorder=2)
    frame(ax, bounds=town_bounds())
    return fig


# ============================================================================================== terrain, energy
def _hill():
    from policosm.geoFunctions.elevation import FunctionProvider
    cx, cy = X0 + 330, Y0 + 300
    return FunctionProvider(lambda x, y: 170 + 25 * np.exp(-(((x - cx) ** 2 + (y - cy) ** 2) / (2 * 150 ** 2))),
                            crs=2154, name="hill"), (cx, cy)


def _hill_contours(ax, cx, cy):
    for r, a in ((60, 0.16), (130, 0.12), (220, 0.08)):
        ax.add_patch(plt.Circle((cx, cy), r, color="#8c6d46", alpha=a, lw=0, zorder=0))


@figure("geoNetworks.grades.add_grades", "policosm.geoNetworks.grades.add_grades", "Street grades",
        "Grade of every street sampled from a synthetic hill (shaded): steepest on its flanks.")
def _():
    from policosm.geoNetworks.grades import add_grades
    provider, (cx, cy) = _hill()
    out = add_grades(edges_(), provider=provider, spacing=10, smooth=0)
    fig, ax = single()
    _hill_contours(ax, cx, cy)
    lc = lines(ax, out.geometry, values=(out["grade"].abs() * 100).values, lw=1.8, vmin=0)
    colorbar(fig, lc, ax, "grade (%)")
    frame(ax, out.geometry)
    return fig


def _arcs_energy(kind):
    from policosm.geoNetworks.energy import bike_energy, walk_energy
    from policosm.geoNetworks.grades import add_grades, to_arcs
    provider, centre = _hill()
    graded = add_grades(edges_(), provider=provider, spacing=10, smooth=0, histogram=True)
    arcs = to_arcs(graded)
    out = walk_energy(arcs) if kind == "walk" else bike_energy(arcs)
    out["j_per_m"] = out["energy"] / out.geometry.length
    return out, centre


def _draw_arcs(out, centre, label):
    fig, ax = single()
    _hill_contours(ax, *centre)
    # each arc is drawn on the right-hand side of its direction of travel
    geoms = [g.offset_curve(-5) for g in out.geometry]
    lc = lines(ax, geoms, values=out["j_per_m"].values, lw=1.3)
    colorbar(fig, lc, ax, label)
    frame(ax, out.geometry)
    return fig


@figure("geoNetworks.energy.walk_energy", "policosm.geoNetworks.energy.walk_energy", "Walking energy",
        "Walking energy per metre of every arc, drawn on the right of its direction: climbing the hill costs more.")
def _():
    out, centre = _arcs_energy("walk")
    return _draw_arcs(out, centre, "J/m")


@figure("geoNetworks.energy.bike_energy", "policosm.geoNetworks.energy.bike_energy", "Cycling energy",
        "Cycling energy per metre of every arc, drawn on the right of its direction: climbing the hill costs more.")
def _():
    out, centre = _arcs_energy("bike")
    return _draw_arcs(out, centre, "J/m")


@figure("geoNetworks.energy.walking_speed", "policosm.geoNetworks.energy.walking_speed", "Walking speed on grades",
        "Walking speed of an adult and an older walker as a function of the grade.")
def _():
    from policosm.geoNetworks.energy import walking_speed
    grades = np.linspace(-0.15, 0.15, 61)
    fig, ax = plt.subplots(figsize=(3, 2.2))
    for profile, color in (("adult", ACCENT), ("older", SECOND)):
        speed, ok = walking_speed(grades, profile)
        ax.plot(grades * 100, np.where(ok, speed, np.nan), color=color, lw=1.6, label=profile)
    ax.set_xlabel("grade (%)", fontsize=6, color=DARK)
    ax.set_ylabel("m/s", fontsize=6, color=DARK)
    ax.tick_params(labelsize=6, length=2, colors=DARK)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.legend(frameon=False, fontsize=6)
    return fig


@figure("geoNetworks.trace_matching.match_segments", "policosm.geoNetworks.trace_matching.match_segments",
        "GPS trace matching", "Noisy GPS segments (orange) assigned to the edges they travel along (blue).")
def _():
    from policosm.geoNetworks.trace_matching import match_segments
    edges = edges_()
    route = [nid(0, 1), nid(1, 1), nid(2, 1), nid(2, 2), nid(2, 3), nid(3, 3), nid(4, 3)]
    rng = np.random.default_rng(2)
    pts = []
    for a, b in zip(route[:-1], route[1:]):
        pa, pb = np.array(NODE_XY[a]), np.array(NODE_XY[b])
        for t in np.linspace(0, 1, 6, endpoint=False):
            pts.append(pa + t * (pb - pa) + rng.normal(0, 4, 2))
    pts.append(np.array(NODE_XY[route[-1]]))
    rows = []
    t0 = pd.Timestamp("2024-05-01", tz="UTC")
    for k, (p, q) in enumerate(zip(pts[:-1], pts[1:])):
        d = float(np.hypot(*(q - p)))
        bearing = float(np.degrees(np.arctan2(q[0] - p[0], q[1] - p[1])) % 360)
        rows.append(("trip", k, t0 + pd.Timedelta(seconds=4 * k), 4.0, d, d / 4.0, bearing,
                     LineString([tuple(p), tuple(q)])))
    segments = gpd.GeoDataFrame(pd.DataFrame(rows, columns=["track", "segment", "start", "dt", "distance", "speed",
                                                            "bearing", "geometry"]), geometry="geometry", crs=CRS)
    matched = match_segments(segments, edges)
    fig, ax = single()
    lines(ax, edges.geometry, color=STREET)
    lines(ax, edges.loc[matched["edge"].unique()].geometry, color=ACCENT, lw=2.4, zorder=2)
    lines(ax, segments.geometry, color=SECOND, lw=0.9, zorder=3)
    points(ax, [Point(p) for p in pts], color=SECOND, s=5, lw=0, zorder=4)
    frame(ax, bounds=(X0 + 30, Y0 - 20, X0 + 400, Y0 + 430), pad=0)
    return fig


# ============================================================================================== geometry functions
@figure("geoFunctions.geodesic_buffer", "policosm.geoFunctions.geodesic.geodesic_buffer", "Geodesic buffer",
        "Circles of 2000 km radius on the ellipsoid drawn in longitude/latitude: they stretch towards the poles.")
def _():
    from policosm.geoFunctions.geodesic import geodesic_buffer
    fig, ax = single()
    for lon in range(-180, 181, 30):
        ax.plot([lon, lon], [-85, 85], color="#eeeeee", lw=0.5, zorder=0)
    for lat in range(-75, 76, 25):
        ax.plot([-180, 180], [lat, lat], color="#eeeeee", lw=0.5, zorder=0)
    for lat, lon in ((0, -110), (35, -30), (58, 70), (-45, 135)):
        circle = geodesic_buffer(lon, lat, 2_000_000, n_points=90)
        polys(ax, [circle], fc=ACCENT, alpha=0.55, ec=ACCENT, lw=0.8)
        points(ax, [(lon, lat)], color=SECOND, s=8)
    ax.set_xlim(-180, 180)
    ax.set_ylim(-85, 85)
    ax.set_aspect("equal")
    ax.set_axis_off()
    fig.set_size_inches(3.4, 1.8)
    return fig


@figure("geoFunctions.asymmetric_line_buffer", "policosm.geoFunctions.linestrings_operation.asymmetric_line_buffer",
        "Asymmetric line buffer", "A line buffered with a radius growing from 2 m at its start to 25 m at its end.")
def _():
    from policosm.geoFunctions.linestrings_operation import asymmetric_line_buffer
    line = LineString([(0, 0), (60, 30), (120, 10), (180, 60)])
    poly = asymmetric_line_buffer(line, 2, 25)
    fig, ax = single()
    fig.set_size_inches(3, 2)
    polys(ax, [poly.simplify(0.3)], fc=ACCENT, alpha=0.3, ec=ACCENT, lw=0.6)
    lines(ax, [line], color=DARK, lw=1.0, zorder=3)
    points(ax, [Point(line.coords[0])], color=SECOND, s=16)
    frame(ax, [poly], pad=3)
    return fig


@figure("geoFunctions.compass_bearing", "policosm.geoFunctions.compass_bearing.compass_bearing", "Compass bearing",
        "Bearing of the segment u to v, measured clockwise from north.")
def _():
    from policosm.geoFunctions.compass_bearing import compass_bearing
    u, v = (0.0, 0.0), (70.0, 45.0)
    bearing = compass_bearing(u, v)
    fig, ax = single()
    fig.set_size_inches(2.4, 2.4)
    ax.annotate("", xy=(0, 85), xytext=(0, 0), arrowprops=dict(arrowstyle="-|>", color="#999999", lw=0.8))
    ax.text(0, 90, "N", ha="center", va="bottom", color=DARK, fontsize=7)
    ax.annotate("", xy=v, xytext=u, arrowprops=dict(arrowstyle="-|>", color=ACCENT, lw=1.6))
    ax.add_patch(Wedge(u, 28, 90 - bearing, 90, color=SECOND, alpha=0.35, lw=0))
    ax.text(14, 34, f"{bearing:.0f}°", color=DARK, fontsize=7)
    points(ax, [u], color=DARK, s=10)
    ax.text(-4, -8, "u", color=DARK, fontsize=7)
    ax.text(v[0] + 2, v[1] + 2, "v", color=DARK, fontsize=7)
    ax.set_xlim(-15, 90)
    ax.set_ylim(-15, 100)
    ax.set_aspect("equal")
    return fig


@figure("geoFunctions.random_points_in_polygon", "policosm.geoFunctions.random_points.random_points_in_polygon",
        "Random points in polygon", "200 points drawn uniformly inside a polygon with a hole.")
def _():
    from policosm.geoFunctions.random_points import random_points_in_polygon
    outer = Polygon([(0, 0), (100, 10), (120, 80), (60, 110), (10, 70)])
    poly = outer.difference(Point(60, 55).buffer(20, quad_segs=8))
    pts = random_points_in_polygon(poly, 200, seed=1)
    fig, ax = single()
    holes_polys(ax, [poly], fc=ACCENT, alpha=0.15, ec=ACCENT, lw=0.8)
    points(ax, pts, color=ACCENT, s=5, lw=0)
    frame(ax, [poly], pad=3)
    return fig


@figure("geoFunctions.nearest", "policosm.geoFunctions.nearest.nearest", "Nearest geometry",
        "Every building (blue) linked to its nearest facility (orange).")
def _():
    from policosm.geoFunctions.nearest import nearest
    buildings = toy_buildings(per_block=1)
    fac = toy_facilities()
    res = nearest(buildings, fac)
    fig, ax = single()
    lines(ax, edges_().geometry, color="#e3e3e3", lw=0.6, zorder=0)
    for geom, idx in zip(buildings.geometry, res["nearest_index"]):
        c, f = geom.centroid, fac.geometry.loc[idx]
        ax.plot([c.x, f.x], [c.y, f.y], color="#999999", lw=0.5, zorder=1)
    polys(ax, buildings.geometry, fc=ACCENT)
    points(ax, fac.geometry, color=SECOND, s=22, marker="D", zorder=5)
    frame(ax, edges_().geometry)
    return fig


# ============================================================================================== spatial functions
@figure("functions.kernel_density", "policosm.functions.kde.kernel_density", "Kernel density",
        "Gaussian kernel density of building centroids evaluated on a grid.")
def _():
    from policosm.functions.kde import kernel_density
    rng = np.random.default_rng(4)
    pts = np.vstack([rng.normal((X0 + 150, Y0 + 350), 55, (60, 2)), rng.normal((X0 + 380, Y0 + 150), 80, (90, 2))])
    res = kernel_density(pts, bandwidth=45, bbox=town_bounds(), size=48)
    fig, ax = single()
    im = ax.imshow(res.density, origin="lower", extent=(res.bbox[0], res.bbox[2], res.bbox[1], res.bbox[3]),
                   cmap=CMAP, interpolation="bilinear", zorder=0)
    points(ax, pts, color="#ffffff", s=2, lw=0, zorder=3, alpha=0.8)
    frame(ax, bounds=res.bbox, pad=0)
    colorbar(fig, im, ax, "density", ticks=[])
    return fig


@figure("functions.envelope", "policosm.functions.boundaries.envelope", "Bounding envelopes",
        "Bounding box (grey), convex hull (blue) and concave hull (orange) of a set of points.")
def _():
    from policosm.functions.boundaries import envelope
    rng = np.random.default_rng(8)
    t = rng.uniform(0, 1.5 * np.pi, 120)
    r = rng.uniform(60, 100, 120)
    gdf = gpd.GeoDataFrame(geometry=[Point(100 + a * np.cos(b), 100 + a * np.sin(b)) for a, b in zip(r, t)],
                           crs=CRS)
    fig, ax = single()
    for method, color, z in (("bbox", "#999999", 1), ("convex", ACCENT, 2), ("concave", SECOND, 3)):
        env = envelope(gdf, method=method, ratio=0.2)
        x, y = env.exterior.xy
        ax.fill(x, y, color=color, alpha=0.12, lw=0, zorder=z)
        ax.plot(x, y, color=color, lw=1.2, zorder=z)
    points(ax, gdf.geometry, color=DARK, s=3, lw=0, zorder=5)
    frame(ax, gdf.geometry, pad=8)
    return fig


@figure("functions.query", "policosm.functions.spatial_index.query", "Spatial query",
        "Buildings intersecting a query polygon (blue) found with an STR-tree index; the others in grey.")
def _():
    from policosm.functions.spatial_index import query
    buildings = toy_buildings(per_block=3)
    area = Point(X0 + 250, Y0 + 250).buffer(140, quad_segs=12)
    hits = query(buildings, area)
    fig, ax = single()
    polys(ax, buildings.geometry, fc="#cccccc")
    polys(ax, hits.geometry, fc=ACCENT, zorder=3)
    x, y = area.exterior.xy
    ax.plot(x, y, color=SECOND, lw=1.2, zorder=4)
    frame(ax, buildings.geometry)
    return fig


@figure("functions.network_boundary", "policosm.functions.boundaries.network_boundary", "Network boundary",
        "Concave envelope of a street network, buffered by 20 m.")
def _():
    from policosm.functions.boundaries import network_boundary
    edges = edges_()
    keep = ~edges.u.isin([nid(i, j) for i in (4, 5) for j in (4, 5)]) & ~edges.v.isin([nid(i, j) for i in (4, 5)
                                                                                        for j in (4, 5)])
    edges = edges[keep]
    env = network_boundary(edges, method="concave", buffer=20, ratio=0.3)
    fig, ax = single()
    holes_polys(ax, env.geometry, fc=ACCENT, alpha=0.18, ec=ACCENT, lw=1.0)
    lines(ax, edges.geometry, color=STREET)
    frame(ax, env.geometry, pad=4)
    return fig


@figure("functions.buildings_centroid", "policosm.functions.centroids.buildings_centroid", "Buildings centroid",
        "Area-weighted centre of the buildings (orange) compared with the centre of the bounding box (grey).")
def _():
    from policosm.functions.centroids import buildings_centroid
    rng = np.random.default_rng(6)
    polys_ = []
    for _ in range(70):
        cx, cy = rng.normal(X0 + 160, 90), rng.normal(Y0 + 330, 90)
        w = rng.uniform(8, 30)
        polys_.append(box(cx, cy, cx + w, cy + w * rng.uniform(0.6, 1.4)))
    for _ in range(20):
        cx, cy = rng.uniform(X0, X0 + 500), rng.uniform(Y0, Y0 + 500)
        polys_.append(box(cx, cy, cx + 8, cy + 8))
    b = gpd.GeoDataFrame(geometry=polys_, crs=CRS)
    c = buildings_centroid(b)
    minx, miny, maxx, maxy = b.total_bounds
    fig, ax = single()
    polys(ax, b.geometry, fc=ACCENT, alpha=0.8)
    points(ax, [Point((minx + maxx) / 2, (miny + maxy) / 2)], color="#999999", s=50, marker="X")
    points(ax, [c], color=SECOND, s=60, marker="X", zorder=6)
    frame(ax, b.geometry)
    return fig


# ---------------------------------------------------------------------------------------------- main
SKIPPED = {
    "policosm.extractors.sirene.read_sirene": "needs a SIRENE stock file (download); nothing to draw on toy data",
    "policosm.geoFunctions.elevation.elevation_at (IGN / Copernicus providers)": "network services or DEM downloads",
    "policosm.readwrite.gps.fetch_osm_trackpoints": "downloads GPS traces from openstreetmap.org",
    "policosm.geoNetworks.convert.gdf_to_gt": "graph-tool not installed in this environment; conversion, no picture",
    "policosm.geoNetworks.spectral / graphlets / metrics scalars": "return numbers or matrices, no spatial picture",
}


def main(argv):
    OUT.mkdir(parents=True, exist_ok=True)
    wanted = argv[1:]
    index, failed = [], []
    for fig_def in FIGURES:
        if wanted and not any(w in fig_def["name"] for w in wanted):
            continue
        try:
            fig = fig_def["draw"]()
            path = save(fig, fig_def["name"])
            size = path.stat().st_size
            print(f"ok    {path.relative_to(ROOT)}  {size / 1024:5.1f} KB")
            index.append({"file": path.name, "function": fig_def["function"], "title": fig_def["title"],
                          "caption": fig_def["caption"]})
        except Exception:  # keep going: report at the end
            plt.close("all")
            failed.append(fig_def["name"])
            print(f"FAIL  {fig_def['name']}")
            traceback.print_exc()
    if not wanted:
        (OUT / "index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{len(index)} figures, index written to {(OUT / 'index.json').relative_to(ROOT)}")
    if failed:
        print("failed:", ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
