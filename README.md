# policosm

A library to extract, explore, analyse and draw OpenStreetMap based city extracts.

*policosm* is formed from Ancient Greek πόλις (pólis, “city”) + κόσμος (kósmos, “universe, order”).

It turns an `.osm` / `.osm.pbf` extract into GeoDataFrames and networks ready
for urban analysis: roads (with foot / bicycle / car access and safety levels),
buildings, green spaces, administrative boundaries and public transport, plus
network tools (simplification, cleaning, isochrones, multimodal travel times)
and street-network measures inspired by [momepy](https://github.com/pysal/momepy)
and [OSMnx](https://github.com/gboeing/osmnx).

## Installation

```bash
pip install -e ".[dev]"
```

Python ≥ 3.10. Core dependencies are pip-installable (numpy, pandas, scipy,
shapely 2, geopandas, networkx, pyosmium, pyproj). Optional extras:
`kde` (scikit-learn), `parquet` (pyarrow), `plot` (matplotlib), `elevation`
(rasterio, for raster elevation models and the Copernicus fallback).
[graph-tool](https://graph-tool.skewed.de/) is used automatically for shortest
paths when it is importable (`backend="auto"`); otherwise scipy is used and
results are identical.

## Quick start

```python
import policosm as pco

# roads: edge table (u, v, geometry + attributes) and node table, in metres
edges, nodes = pco.extractors.roads_network("city.osm.pbf", country_iso3="fra", simplify=True)

buildings = pco.extractors.buildings_polygons("city.osm.pbf", project_to_meters=True)
parks = pco.extractors.green_spaces("city.osm.pbf", project_to_meters=True)
routes, stops, transit_edges = pco.extractors.transit_network("city.osm.pbf")
```

From the command line:

```bash
policosm city.osm.pbf -o roads.gpkg --country fra --simplify -v
```

## Data model

Every network is an **edge table**: a `GeoDataFrame` with

| column | meaning |
|---|---|
| `u`, `v` | node ids (OSM node ids for extracted roads) |
| `geometry` | LineString from `u` to `v`, in a projected metric CRS |
| `highway`, `level` | OSM highway tag and its 0–8 importance level |
| `one_way`, `lanes`, `width`, `max_speed` | parsed from tags with country defaults |
| `foot`, `foot_safety` | pedestrian access and safety (−1 forbidden … 3 designated) |
| `bicycle`, `bicycle_safety` | cycling access and safety (0 mixed traffic … 3 separated track) |
| `motorcar` | car access |
| `bridge`, `tunnel` | the segment is on a bridge / in a tunnel (does not follow the terrain) |
| `path` | node ids of the original OSM chain (after simplification) |
| `layer` | network layer: `road`, `transit` or `virtual` (see below) |

Directed extracts contain one row per arc (`u → v`); two-way streets have two
rows. The **node table** is indexed by node id with Point geometries.
`policosm.geoNetworks.convert` converts both to and from networkx graphs
(`gdf_to_nx`, `nx_to_gdf`).

## Multi-layer networks

Every edge carries a `layer`. Roads are `road`, public-transport rides are
`transit`, and artificial links are `virtual`: building branches created by
`add_nodes`, component connectors, stop connectors, boarding and alighting.
Layers share nodes by id; a node touched by two layers is a **transfer node**
(a building entrance on a street, a stop on the road network).

```python
from policosm.geoNetworks import add_nodes, layers, travel_time

# buildings branched to their nearest street: the branches are "virtual"
net, mapping = add_nodes.add_nodes(roads, building_centroids)
net = layers.combine_layers(net, transit_edges)       # tables already tagged

layers.layer_summary(net)                              # edges, nodes, length, transfers per layer
entrances = layers.transfer_nodes(net, between=("road", "virtual"))
streets = layers.select_layers(net, "road")            # isolate a computation on one layer

# per-layer rules: a column, a number, a callable, or None (= forbidden)
costs = layers.layer_weights(net, {
    "road": "time",
    "transit": lambda r: r.travel_time + 120,          # boarding penalty
    "virtual": 0,
})
times = travel_time.reachable_nodes(costs, sources=[origin], weight="cost", directed=True)
```

`MultimodalNetwork` branches every stop to the streets exactly like the
buildings (the nearest walkable edge is split, a `virtual` connector is added)
and joins all walking components, so every building and stop is reachable on
foot. `MultimodalNetwork.travel_times(origins, rules={"transit": None})` accepts
the same rules (layers not listed keep their `time`). Worked example:
[examples/notebooks/multilayer-network.ipynb](examples/notebooks/multilayer-network.ipynb).

## 15-minute coverage by mode

Pile up the 15-minute isochrones of every building on foot, by bike and by car;
each 50 m cell gets the number of isochrones covering it (low = poorly served):

```python
from policosm.geoNetworks import coverage

roads, nodes = pco.extractors.roads_network("city.osm.pbf", directed=True, country_iso3="fra")
buildings = pco.extractors.buildings_polygons("city.osm.pbf", epsg=roads.crs.to_epsg())
results = coverage.coverage_by_mode(roads, buildings.centroid, nodes, threshold_s=900, directed=True)
results["bicycle"].plot()                                   # heat map (share of buildings)
results["bicycle"].to_polygons(bins=5).to_file("bike.gpkg") # classes to overlay on a map
coverage.coverage_difference(results["motorcar"], results["bicycle"])
```

Car times come from `travel_time.car_travel_time`: speed limits (`maxspeed` or
urban defaults) times a daytime traffic factor, plus delays at traffic lights,
stop and give-way signs and junctions read from OSM nodes. Every table can be
overridden. Example: [examples/notebooks/isochrone-coverage.ipynb](examples/notebooks/isochrone-coverage.ipynb).

## Elevation, grades and GPS speeds

Elevation comes from the most precise source available: IGN LiDAR HD (50 cm) then
RGE ALTI in France, Copernicus GLO-30 everywhere else, or any raster you provide.

```python
from policosm.geoFunctions import elevation
from policosm.geoNetworks import grades, trace_matching
from policosm.readwrite import gps

elevation.elevation_at(points)                        # auto: IGN in France, Copernicus elsewhere
graded = grades.add_grades(roads)                     # ele_u, ele_v, climb, descent, grade, max_grade
# own model first, Copernicus for the gaps
dem = elevation.ChainProvider([elevation.RasterProvider("dtm.tif"), elevation.CopernicusProvider()])
graded = grades.add_grades(roads, provider=dem, spacing=30)

points = gps.fetch_osm_trackpoints((4.80, 45.755, 4.85, 45.785), cache_dir="gps-cache")  # public OSM traces
segments = gps.trace_segments(points, crs=roads.crs)
tracks = gps.classify_tracks(segments)                # foot / bicycle / motorised from speeds
passages = trace_matching.edge_passages(trace_matching.match_segments(segments, graded), graded)
trace_matching.speed_by_grade(passages, graded, modes=tracks)
```

Bridges and tunnels follow a straight line between the points where they meet the
ground. Trace names and author links are dropped unless `keep_metadata=True`.
Example: [examples/notebooks/gps-speed-and-slope.ipynb](examples/notebooks/gps-speed-and-slope.ipynb).

## Package map

| module | content |
|---|---|
| `classes.roads` | `Roads` pyosmium handler: tag parsing, directed/undirected networks |
| `classes.buildings`, `classes.green_spaces` | `Buildings`, `GreenSpaces` area handlers |
| `classes.boundaries` | `Boundaries`: administrative boundaries |
| `classes.transportation` | `Transportation`: PTv2 routes, stops, transit edges |
| `classes.multimodal` | `MultimodalNetwork`: walk + transit network and travel times |
| `classes.distances` | `Distances`: network distance matrices and a KDE metric |
| `extractors` | one-call functions wrapping the classes |
| `geoNetworks` | network processing and analysis (see below) |
| `geoFunctions` | bearings, line cutting/joining, asymmetric buffers, nearest, geodesic circles, random points, elevation providers |
| `functions` | layer envelopes, weighted centroids, kernel density, spatial index |
| `readwrite` | `write_network` / `read_network` (GeoPackage, GeoParquet, GeoJSON, GraphML, pickle); GPX and OSM GPS traces (`gps`) |
| `utils` | OSM tag parsing, access tables, levels, projections |

## Network processing and analysis (`policosm.geoNetworks`)

```python
from policosm.geoNetworks import clean, centrality, isochrone, metrics, travel_time

edges = clean.clean_network(edges, keep_largest_component=True)
metrics.basic_stats(edges, area=city_area_m2)          # OSMnx-style summary
local = metrics.local_metrics(edges, radius=400, distance="length")   # momepy subgraph()
mca = centrality.multiple_centrality_assessment(edges, radius=800)
poly = isochrone.IsochroneCalculator(edges, mode="bicycle").compute(origin_point, threshold_s=900)
```

| module | content |
|---|---|
| `convert` | `gdf_to_nx`, `nx_to_gdf`, `nodes_from_edges` |
| `simplify`, `simplify_rdp` | merge degree-2 chains (directed or not), Douglas–Peucker geometries |
| `layers` | `layer` column: combine, select, transfer nodes, per-layer cost rules |
| `clean`, `filter`, `components` | loops, duplicates, components; filter by mode/level/attribute, clip; connect components |
| `snap_to_network`, `add_nodes` | snap points to edges; insert points (e.g. buildings) by splitting edges |
| `travel_time`, `isochrone` | travel-time weights (realistic urban car model), reachability, single/multi-origin isochrone polygons |
| `coverage` | piled-up isochrones of every building: coverage heat maps and polygons, comparison of modes |
| `grades` | elevation profiles of edges: climb, descent, grade, max grade; bridges and tunnels |
| `trace_matching` | GPS segments to edges, passages, observed speeds, speed by grade |
| `preprocessing` | `close_gaps`, `extend_lines`, `consolidate_intersections`, `roundabout_simplification`, `remove_false_nodes` |
| `metrics` | meshedness, gamma, cyclomatic, degree proportions, cul-de-sac length, densities, circuity, orientation entropy, `basic_stats`, `local_metrics` |
| `centrality` | closeness, betweenness, straightness, reach, gravity, PageRank, information centrality, clustering, diameter/radius, MCA |
| `strokes` | COINS street continuity (strokes) and stroke metrics |
| `space_syntax` | dual graph, mean depth, integration, choice, angular NAIN/NACH |
| `graphlets`, `spectral` | per-node graphlet counts; adjacency/Laplacian spectra, algebraic connectivity |

Each module docstring maps its functions to the momepy / OSMnx equivalent and
documents every deviation (e.g. NaN instead of negative meshedness on tiny graphs).

## Tests

```bash
pytest                      # whole suite
pytest -m "not integration" # skip the tests parsing tests/data extracts
pytest --cov=policosm       # coverage
```

## Licence

MIT — created in 2016 in the ComplexCity Lab, @author: github.com/fpfaende.
