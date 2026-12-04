# User guide

Each chapter is an executed Jupyter notebook on a real OpenStreetMap extract of Lyon (France). The notebooks are in
[`examples/notebooks`](https://github.com/ComplexCity/policosm/tree/master/examples/notebooks); run one next to a
clone of the repository (the extract is `tests/data/69123.pbf`) or on your own city.

## Getting the data

- [Extracting OSM layers](tutorials/extract-osm-layers.ipynb) — roads with per-mode access, buildings, green spaces,
  facilities, public transport and boundaries.
- [Graphs and locations](tutorials/graphs-and-locations.ipynb) — from edge tables to networkx, graph-tool and scipy;
  putting any location (addresses, buildings, stops) onto the network.
- [Facilities from SIRENE and OSM](tutorials/sirene-and-osm-facilities.ipynb) — French establishments merged with
  OSM without duplicates.

## Street networks

- [Cleaning and simplifying](tutorials/network-cleaning.ipynb)
- [Measuring networks](tutorials/network-analysis.ipynb) — metrics, centralities, space syntax, strokes, spectral
  measures.
- [Multi-layer networks](tutorials/multilayer-network.ipynb) — streets, public transport and transfers in one
  network.

## Travel and accessibility

- [Travel times and isochrones](tutorials/travel-times-and-isochrones.ipynb) — walking, cycling and driving
  isochrones buffered along the streets.
- [Safe cycling](tutorials/safe-cycling.ipynb) — fastest versus safest routes and isochrones with a custom cost.
- [Isochrone coverage](tutorials/isochrone-coverage.ipynb) — how much of the city every building reaches, by mode.
- [Green exposure](tutorials/green-exposure.ipynb) — the green people meet along streets, and the distance to the
  nearest green.

## Terrain and energy

- [Elevation, grades and GPS speeds](tutorials/gps-speed-and-slope.ipynb)
- [Energy model](tutorials/energy-model.ipynb) — walkers, cyclists and cars on slopes, by population profile.

## Tools

- [Spatial tools and input/output](tutorials/spatial-tools-and-io.ipynb)

```{toctree}
:hidden:
:caption: Getting the data

tutorials/extract-osm-layers
tutorials/graphs-and-locations
tutorials/sirene-and-osm-facilities
```

```{toctree}
:hidden:
:caption: Street networks

tutorials/network-cleaning
tutorials/network-analysis
tutorials/multilayer-network
```

```{toctree}
:hidden:
:caption: Travel and accessibility

tutorials/travel-times-and-isochrones
tutorials/safe-cycling
tutorials/isochrone-coverage
tutorials/green-exposure
```

```{toctree}
:hidden:
:caption: Terrain and energy

tutorials/gps-speed-and-slope
tutorials/energy-model
```

```{toctree}
:hidden:
:caption: Tools

tutorials/spatial-tools-and-io
```
