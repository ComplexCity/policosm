---
html_theme.sidebar_secondary.remove: true
---

# policosm

**Street networks from OpenStreetMap, read in depth.**

policosm turns an OpenStreetMap extract (`.osm.pbf`) into street networks that know, for each street and each
direction, whether you may walk, cycle or drive there and how safe it is, together with lanes, widths, speed
limits, traffic lights, bridges and tunnels. On these networks it computes precise travel times and isochrones for
pedestrians, cyclists and drivers, takes slopes and effort into account, and extracts the layers that make a city
around the streets: buildings, everything green, facilities and public transport.

*policosm* is formed from Ancient Greek πόλις (pólis, "city") and κόσμος (kósmos, "order, world").

```python
import geopandas as gpd
import policosm as pco
from policosm.geoNetworks.isochrone import IsochroneCalculator

edges, nodes = pco.extractors.roads_network("lille.osm.pbf", country_iso3="fra", directed=True)
origin = gpd.points_from_xy([3.0700], [50.6366], crs=4326).to_crs(edges.crs)[0]   # Lille-Flandres station
bike = IsochroneCalculator(edges, mode="bicycle", directed=True)
ten_minutes = bike.compute(origin, threshold_s=600)        # polygon, cut exactly where the 10 minutes end
```

::::{grid} 1 2 2 3
:gutter: 3

:::{grid-item-card} {fas}`rocket` Getting started
:link: getting-started
:link-type: doc

Install, read your first extract, and the edge table every function shares.
:::

:::{grid-item-card} User guide
:link: user-guide
:link-type: doc

Executed tutorials: extraction, networks, isochrones by mode, safe routes, slopes and energy.
:::

:::{grid-item-card} Gallery
:link: gallery
:link-type: doc

What each function does, in one picture.
:::

:::{grid-item-card} API reference
:link: api/index
:link-type: doc

Every public function and class, from the docstrings.
:::

:::{grid-item-card} Case studies
:link: case-studies
:link-type: doc

Published research built with policosm: the Lille metropolitan area, Shanghai, Central Java.
:::

:::{grid-item-card} policosm and OSMnx
:link: osmnx
:link-type: doc

How the two libraries differ, and how to use them together.
:::
::::

## What it does

**Extract** — roads with per-mode access and safety levels, buildings with heights, everything alive (trees, tree
rows, hedges, grass, flowerbeds, forests, parks...) as points, lines and polygons, shops and services, public
transport routes and stops, administrative boundaries. In France, establishments of the SIRENE register.

**Build networks** — clean and simplify, keep directions and contraflow lanes, stack road and public transport
layers, link any location (buildings, addresses, stops) onto the streets, convert to networkx, graph-tool or scipy.

**Travel** — travel times for walking, cycling and driving (speed limits, traffic, delays at intersections),
isochrones buffered along the streets and cut where the budget ends, any custom cost (safety, slope, effort),
coverage of a whole city building by building, green exposure along streets.

**Terrain and effort** — elevation from the best available source, grades along each street, an energy model per
street for walkers, cyclists and cars, observed speeds from GPS traces.

**Measure** — network metrics, centralities, space syntax, strokes, spectral measures.

```{toctree}
:hidden:
:maxdepth: 2

getting-started
user-guide
gallery
api/index
case-studies
assumptions
osmnx
changelog
```
