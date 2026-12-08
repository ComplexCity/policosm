# Case studies

Published research built with policosm. If you use policosm in a publication, tell us and we will add it here.

## Cycling networks of the Métropole Européenne de Lille (France)

:::{div} case-study
Pfaender, F., Mahdjoub, M. and Ostrosi, E. (2025). A Data-Driven Framework for Sustainability and Ergonomic Design
of Urban Cycling Networks in the Métropole Européenne de Lille. *Sustainability* 17(20), 9321.
[doi:10.3390/su17209321](https://doi.org/10.3390/su17209321) (open access, CC BY).
:::

How safely and how far can people cycle across a metropolitan area? The study cuts the
OpenStreetMap data of the MEL with `osmium extract`, then extracts the road network with policosm: 278,813 directed
edges in the CC50 projection (EPSG:3950), with lanes, widths and speed limits, bicycle access and the cycling
safety degree of every edge, from 0 (shared with motor traffic) to 3 (separated cycleway). The cycling network is the
subgraph where bicycles are allowed.

From an IRIS unit, a 30-minute bicycle isochrone at 15 km/h is cut on the network, every reached street is
buffered, with short walks at the ends of the last streets, and the safety of the streets inside it is mapped.
Laid over a kernel density of employment, the isochrones show that some peripheral employment centres are poorly
connected to the central hub and to each other: discontinuities, unsafe segments and missing links, not distance
alone, limit cycling access. The paper turns them into targeted micro-interventions, tested by editing the graph
and recomputing the isochrones.

In policosm: `extractors.roads_network` (`bicycle`, `bicycle_safety`, `directed=True`), `geoNetworks.simplify`,
`geoNetworks.filter.filter_by_mode`, `geoNetworks.isochrone.IsochroneCalculator`. The
[safe cycling tutorial](tutorials/safe-cycling.ipynb) applies the same approach to Lyon, with safety as a routing cost.

## Green exposure in Shanghai (China)

:::{div} case-study
Pfaender, F., Valsecchi, F., Sun, X. and Chen, W. (2022). Green Exposure as a People-Centered Metric for Green
Infrastructures: A Shanghai Case Study. In A. Cheshmehzangi (ed.), *Green Infrastructure in Chinese Cities*,
Urban Sustainability, Springer, 223–263.
[doi:10.1007/978-981-16-9174-4_10](https://doi.org/10.1007/978-981-16-9174-4_10).
:::

Green infrastructure is usually counted as static objects: hectares of parks, square metres per inhabitant. The
chapter proposes *exposure* instead: how much green people meet where they live and move. The ways of the whole
Shanghai province are extracted from OpenStreetMap with policosm and reduced to road levels; each way is widened to
its carriageway from its lane count and lane width, then buffered by 15 m (the sidewalk and what is seen from it,
up to the buildings). The share of green in that band is computed for 156,432 ways. A second measure, the distance
to the nearest green space, comes from Voronoi regions around green polygons approximated as circles. Both are
compared over 5,000 communities and confronted with fieldwork in selected neighbourhoods.

In policosm: `extractors.green_spaces` and `extractors.roads_network` (`level`, `lanes`, `width`), and the two
measures as `geoNetworks.green_exposure.street_green_ratio` and `geoNetworks.green_exposure.distance_to_green`.
The [green exposure tutorial](tutorials/green-exposure.ipynb) applies them to Lyon.

## The Java Model: time-weighted network analysis of the desakota (Central Java, Indonesia)

:::{div} case-study
Mars, N. and Pfaender, F. (2021). The Java Model: A Time-weighted Network Analysis of the Desakota.
*The Evolving Scholar*, IFoU 14th edition (published 2022), TU Delft OPEN Publishing.
[doi:10.24404/6155dbc224a29800097051ff](https://doi.org/10.24404/6155dbc224a29800097051ff) (open access, CC BY).
:::

*Desakota* names the regions of Asia where city and countryside interweave: dense villages, farms and industry
along the roads, without the centre and periphery of a Western metropolis. The study reads a 130 × 130 km
OpenStreetMap extract of Central Java (Semarang to Yogyakarta, around the volcanoes) with policosm, reduces the
`highway` values to road levels 2 to 8, simplifies the network and weights every edge with a travel time from its
length and the speeds observed on Indonesian roads (10 to 38 km/h).

Shortest paths between 17 anchor towns form a backbone; around each of its 812 vertices a 30-minute *isochrone
tree* is grown, and the union of their concave hulls draws a one-hour corridor. Closeness and betweenness
centralities (graph-tool) show village-to-village lattices that work without a single hierarchy, and Central Java
as a single linear "city" looping along the highways, a reading that questions how much a new toll road would add.

In policosm: `extractors.roads_network` (`level`), `geoNetworks.simplify`, `geoNetworks.travel_time`,
`geoNetworks.isochrone`, `geoNetworks.centrality` with the graph-tool backend.

## Citing policosm

```bibtex
@software{policosm,
  author = {Pfaender, Fabien},
  title  = {policosm: street networks from OpenStreetMap for urban analysis},
  url    = {https://github.com/ComplexCity/policosm},
  year   = {2026},
  version = {0.2}
}
```
