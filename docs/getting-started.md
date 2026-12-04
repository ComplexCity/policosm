# Getting started

## Installation

policosm needs Python 3.10 or newer.

```bash
pip install policosm
```

Optional extras:

| extra | adds | for |
|---|---|---|
| `kde` | scikit-learn | kernel density estimation |
| `parquet` | pyarrow | GeoParquet files, the SIRENE parquet file |
| `plot` | matplotlib | maps in the tutorials |
| `elevation` | rasterio | elevation rasters (IGN RGE ALTI, Copernicus) |
| `all` | all of the above | |

```bash
pip install "policosm[all]"
```

### graph-tool (optional)

[graph-tool](https://graph-tool.skewed.de/) is used automatically when it can be imported (`backend="auto"`). It is
much faster for whole-graph centralities such as betweenness and closeness; bounded searches (isochrones) are as
fast with scipy, and the results are identical. graph-tool is not on PyPI; install it from conda-forge:

```bash
micromamba create -n policosm-gt -c conda-forge python=3.11 graph-tool geopandas pyosmium scipy
micromamba run -n policosm-gt pip install policosm
```

## Data

policosm reads OpenStreetMap extracts in `.osm` or `.osm.pbf` format, for instance from
[Geofabrik](https://download.geofabrik.de/) (countries and regions) or [BBBike](https://extract.bbbike.org/)
(custom areas). Cut a city out of a regional file with [osmium](https://osmcode.org/osmium-tool/):

```bash
osmium extract --bbox 2.95,50.55,3.25,50.72 nord-pas-de-calais-latest.osm.pbf -o lille.osm.pbf
```

## A first network

```python
import policosm as pco

edges, nodes = pco.extractors.roads_network("lille.osm.pbf", country_iso3="fra")
edges[["highway", "level", "foot", "foot_safety", "bicycle", "bicycle_safety", "motorcar", "max_speed"]].head()
```

`country_iso3` selects the national access rules of the OSM wiki (who may use a track, a path, a pedestrian street
by default) and the side of the road traffic keeps to. The result is projected to a metric CRS automatically.

## The edge table

Every network in policosm is an **edge table**: a GeoDataFrame with one row per street segment.

| column | meaning |
|---|---|
| `u`, `v` | OSM node ids at both ends; the geometry goes from `u` to `v` |
| `geometry` | LineString in a metric CRS |
| `highway`, `level` | OSM highway value and a 0–8 road hierarchy |
| `one_way`, `lanes`, `width`, `max_speed` | parsed from the tags, with national defaults |
| `foot`, `bicycle`, `motorcar` | whether the mode may use the segment (in the direction `u → v` for directed networks) |
| `foot_safety`, `bicycle_safety` | −1 forbidden, 0 among fast traffic, 1 calm street, 2 lane or shared path, 3 separated |
| `bridge`, `tunnel`, `layer` | structure flags and the network layer (`road`, `transit`, `virtual`) |

With `directed=True` every row is an arc that can be travelled: a two-way street gives two arcs, a contraflow cycle
lane in a one-way street gives an extra bicycle arc. Analyses add their own columns (`time`, `grade`, `energy`...)
only when you call them, and any column can serve as a cost.

Because it is a plain GeoDataFrame, the edge table can be saved to GeoPackage or Parquet, plotted, filtered with
pandas, and converted to a graph when needed:

```python
from policosm.geoNetworks.convert import gdf_to_nx, gdf_to_gt
graph = gdf_to_nx(edges, directed=True)
```

Next: the [user guide](user-guide.md) walks through every part of the library on a real city.
