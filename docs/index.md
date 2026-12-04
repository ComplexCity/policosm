# policosm

**Urban street networks from OpenStreetMap**: extraction, network analysis, travel times and isochrones,
15-minute city accessibility, energy and green spaces.

*policosm* is formed from Ancient Greek πόλις (pólis, "city") + κόσμος (kósmos, "universe, order").

It turns an `.osm` / `.osm.pbf` extract into GeoDataFrames and networks ready for urban analysis:

- **Extraction**: roads with foot, bicycle and car access and safety levels; buildings; everything green and alive
  (trees, hedges, grass, flowers, forests, parks...); shops and services; public transport; administrative
  boundaries. In France, establishments of the SIRENE register.
- **Networks**: cleaning, simplification, multi-layer and multimodal networks, conversion to networkx, graph-tool and
  scipy, linking any location (buildings, addresses, facilities) to the streets.
- **Measures**: street-network metrics, centralities, space syntax, strokes, spectral measures, concentric
  measures with stochastic null models.
- **Travel and accessibility**: travel times for walking, cycling and driving (speed limits, traffic, delays at
  intersections), isochrones, isochrone coverage of every building, facilities within 15 minutes of every building,
  tiled to scale to countries.
- **Terrain and energy**: elevation, grades, GPS speeds, and an energy model per edge for walkers, cyclists and cars
  (time, metabolic or battery energy, fuel and CO2).

```python
import policosm as pco

edges, nodes = pco.extractors.roads_network("city.osm.pbf", country_iso3="fra")
buildings = pco.extractors.buildings_polygons("city.osm.pbf", project_to_meters=True)
green = pco.extractors.green_spaces("city.osm.pbf", project_to_meters=True)
pois = pco.extractors.facilities("city.osm.pbf", project_to_meters=True)
```

Start with the [installation](installation.md), then the [tutorials](tutorials/index.md); every public function is
documented in the [API reference](api/extractors.md).

Every network is an **edge table**: a GeoDataFrame with `u`, `v`, a LineString `geometry` in a metric CRS and the
attributes of the street (`highway`, `level`, `one_way`, `max_speed`, `foot`, `bicycle`, `motorcar`, `layer`...).
Analyses add their own columns only when you call them.
