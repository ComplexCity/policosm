# Tutorials

Each tutorial is an executed Jupyter notebook on a real extract of Lyon (France). The notebooks are in
[`examples/notebooks`](https://github.com/ComplexCity/policosm/tree/master/examples/notebooks): download one and
run it next to a clone of the repository (the Lyon extract is `tests/data/69123.pbf`).

**Getting the data**

- [Extracting OSM layers](extract-osm-layers.ipynb): roads, buildings, green spaces, facilities, transit, boundaries.
- [Graphs and locations](graphs-and-locations.ipynb): networkx, graph-tool and scipy graphs; any place on the network.
- [SIRENE and OSM facilities](sirene-and-osm-facilities.ipynb): French establishments merged with OSM.

**Street networks**

- [Cleaning and simplifying](network-cleaning.ipynb)
- [Measuring networks](network-analysis.ipynb): metrics, centrality, space syntax, strokes, spectral measures.
- [Multi-layer networks](multilayer-network.ipynb): roads, public transport and transfers.

**Travel and accessibility**

- [Travel times and isochrones](travel-times-and-isochrones.ipynb)
- [Isochrone coverage](isochrone-coverage.ipynb): how much of the city each building reaches, by mode.
- [The 15-minute city](fifteen-minute-city.ipynb): facilities within 15 minutes of every building, at country scale.
- [Network or urban structure](network-or-urban-structure.ipynb): concentric measures and null models.

**Terrain and energy**

- [Elevation, grades and GPS speeds](gps-speed-and-slope.ipynb)
- [Energy model](energy-model.ipynb): walkers, cyclists and cars on slopes.

**Tools**

- [Spatial tools and input/output](spatial-tools-and-io.ipynb)
