# policosm and OSMnx

[OSMnx](https://osmnx.readthedocs.io/) (Boeing, 2025, *Geographical Analysis* 57(4), 567–577,
[doi:10.1111/gean.70009](https://doi.org/10.1111/gean.70009)) is the reference tool to get the street network of
any place in the world in a few lines: geocoding, download from the Overpass API, a routable networkx graph cleaned
by simplification and intersection consolidation, standard indicators, routing and plots.

policosm does not try to replace it. It starts from a local OpenStreetMap extract and reads more of the tagging of
each street: who may use it, in which direction and how safely; how many lanes, how wide, how fast; where the
traffic lights, stops and give-ways are; whether it is a bridge or a tunnel. It keeps networks as GeoDataFrame edge
tables and builds on them what urban studies of walking and cycling need: isochrones cut exactly where the time
budget ends, custom costs such as safety or effort, slopes and energy per street, public transport layers, and the
layers around the streets (green spaces, buildings, facilities).

**Use OSMnx** to get a clean drivable or walkable graph and standard indicators quickly, anywhere.
**Use policosm** when your study depends on how safe a street is for walking or cycling, how steep it is, or how it
connects to transit and to the places people go. Both exchange GeoDataFrames, so they combine easily.

## Side by side

Compared with OSMnx 2.2 ([user reference](https://osmnx.readthedocs.io/en/stable/user-reference.html)).

| | OSMnx | policosm |
|---|---|---|
| Data | Overpass download by place, address, point, bbox or polygon; local OSM XML and PBF files | local `.osm` / `.osm.pbf` extracts read with pyosmium |
| Geocoding | Nominatim (`geocode`, `geocode_to_gdf`) | — |
| Network model | networkx `MultiDiGraph` | GeoDataFrame edge table (directed or undirected), converted to networkx, graph-tool or scipy on demand |
| Modes | `network_type` presets (`walk`, `bike`, `drive`...) or an Overpass filter | every street kept with `foot`, `bicycle`, `motorcar` access per direction, national access rules of the OSM wiki |
| Safety | — | `foot_safety`, `bicycle_safety` (−1 to 3) from sidewalk, cycleway and road-level tags; contraflow cycle arcs |
| Lanes, width, speed limit | raw tag strings | parsed numbers with national defaults |
| Traffic controls | — | signals, stops, give-ways, mini-roundabouts, used as delays in car travel times |
| Simplification | `simplify_graph`, `consolidate_intersections` | `simplify` keeping chosen attributes, `preprocessing.consolidate_intersections`, `roundabout_simplification` |
| Travel times | free-flow from `maxspeed` or mean per highway type | per mode; cars with traffic factors and intersection delays; walking and cycling speeds from slope |
| Isochrones | example notebook (ego graph, then hull or buffers) | `IsochroneCalculator`: buffered along streets, cut where the budget ends, any cost column, many origins |
| Elevation | node elevations from a raster or Google; grade between the two ends | profiles sampled along each street (IGN in France, Copernicus elsewhere, any raster); bridges and tunnels interpolated |
| Energy | — | per street, for walkers, cyclists (including e-bikes) and cars, by population profile |
| Public transport | — | PTv2 routes and stops, multi-layer networks with transfers |
| Other OSM layers | `features_from_*` for any tag | dedicated extractors with typed attributes: buildings and heights, green spaces and plants, facilities, boundaries |
| Statistics | `basic_stats`, bearings and orientation entropy | metrics, centralities, space syntax, strokes, graphlets, spectral measures, orientation entropy |
| Plotting | `plot_graph`, routes, figure-ground, orientation | GeoDataFrame plotting (matplotlib) |

## From OSMnx to policosm

```python
import osmnx as ox

G = ox.project_graph(ox.graph_from_place("Lille, France", network_type="bike"))
nodes, edges = ox.convert.graph_to_gdfs(G)
edges = edges.reset_index()            # u, v, key as columns: a directed policosm edge table
edges = edges.rename(columns={"maxspeed": "max_speed", "oneway": "one_way", "osmid": "osm_id"})
```

The policosm columns that OSMnx does not produce (`foot`, `bicycle`, `motorcar`, safety levels, `level`) are
missing; functions that need them say so. Pass `directed=True`: OSMnx has one edge per direction.

## From policosm to OSMnx

```python
import networkx as nx
import osmnx as ox
from policosm.geoNetworks.convert import nodes_from_edges

e = edges.copy()                                   # a directed policosm network
e["key"] = e.groupby(["u", "v"]).cumcount()
e["length"] = e.geometry.length
e["osmid"] = e.index
nodes = nodes_from_edges(edges).rename_axis("osmid")
G = ox.convert.graph_from_gdfs(nodes, e.set_index(["u", "v", "key"]))
nx.set_node_attributes(G, ox.stats.count_streets_per_node(G), "street_count")
```

The OSMnx part of this page was checked against OSMnx 2.2.0.
