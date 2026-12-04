# API reference

Every public function and class, generated from the docstrings (numpy style).

| subpackage | contents |
|---|---|
| [extractors](extractors.md) | one call per OSM layer: roads, buildings, green spaces, facilities, transit, boundaries; SIRENE |
| [classes](classes.md) | the osmium handlers behind the extractors, and network classes |
| [geoNetworks](geoNetworks.md) | network cleaning, conversion, travel times, isochrones, layers, grades, energy, measures |
| [geoFunctions](geoFunctions.md) | geodesic buffers, bearings, nearest neighbours, line operations, elevation |
| [functions](functions.md) | kernel density, centroids, boundaries, spatial indexes |
| [readwrite](readwrite.md) | reading and writing networks, GPS traces |
| [utils](utils.md) | OSM tag parsing, projections |

```{toctree}
:hidden:

extractors
classes
geoNetworks
geoFunctions
functions
readwrite
utils
```
