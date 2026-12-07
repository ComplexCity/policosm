# Modelling assumptions

policosm turns OpenStreetMap tags into numbers: road levels, safety scores, speeds, waiting times. Some of
these numbers come from published sources, which the API documentation cites. Others are **choices made by
policosm's author**, with no published reference. This page lists the largest of them, so that results can be
read with the right caution and the choices can be changed.

## Road levels (`level`)

**This is the largest assumption in the library.** Each road gets an integer `level` from 0 (not usable) to 8
(motorway), computed from its OSM `highway` tag by {func}`policosm.utils.levels.get_level`. The grouping was
designed by the author of policosm in 2016. It is not taken from a standard, and it has not been validated
against observed traffic, speeds or uses.

### The classification

| level | `highway` values | car speed used (km/h) |
|------:|------------------|----------------------:|
| 0 | construction, demolished, raceway, abandoned, disused, no, projected, planned, proposed, razed, dismantled, historic | 3 |
| 1 | steps, stairway, stairs, elevator, corridor, hallway, slide | 4 |
| 2 | footway, cycleway, path, track, pedestrian, bridleway, platform, service, services, bus, busway, bus_guideway, bus_stop, access, access_ramp, via_ferrata, emergency_access_point, emergency_bay, traffic_island, virtual, byway, rest_area, escape | 5 |
| 3 | residential, unclassified, living_street, lane, alley, crossing, ford, psv, bridge, yes, unknown | 30 |
| 4 | tertiary, tertiary_link, road, roundabout, turning_circle, ice_road | 40 |
| 5 | secondary, secondary_link | 50 |
| 6 | primary, primary_link | 70 |
| 7 | trunk, trunk_link | 81 |
| 8 | motorway, motorway_link, ramp | 110 |

Any other value gets level 3 (`DEFAULT_LEVEL`), and a warning is logged once per value. The table also
catches a few non-standard values and typos found in the data (`cyleway`, `foo`).

### Using levels for national network studies

For a whole-country study, such as a comparison of regions across France or islands across
Indonesia, `level` provides a reproducible first grouping of the mapped network. For example,
measure the kilometres in each class, then examine how connected the network is when retaining
levels 4–8. Report the OSM extract date, the level table, the threshold and how the analysis
counts two-way streets. Preserve the original `highway` tag for interpreting the result.
A gap in the higher-level network is a reason to inspect the underlying tags and connections.
Local roads below the cutoff may be the only links between settlements.

A pilot in the commune of Lille compared a January 2026 OSM extract with the metropolitan
authority's SIREO hierarchy. Of 355.90 km sampled, 340.58 km had an unambiguous match within
15 m and a known municipal class. Assigning each OSM type its most frequent municipal class
in that same sample gave 83.7% agreement by length. Grouping those types by Policosm level
gave 82.9%. This small difference supports using the level for exploratory summaries in Lille.
Transfer to national networks needs checks across urban and rural areas and against local
classifications where available. For access or accessibility analysis, inspect the facility
and mode tags: level 2 alone combines cycleways, footways, busways and service roads.
See the [Lille hierarchy dataset](https://www.data.gouv.fr/datasets/hierarchisation-des-troncons-de-voirie-mel-1).

### Unknown and missing highway values

| Source data | Current extraction behavior |
|---|---|
| `highway=road` | Level 4, alongside tertiary. OSM uses this value when the road class is unknown. |
| `highway=unknown` | Explicit entry at level 3. |
| An unfamiliar `highway` value | Fallback to level 3, with a warning once per distinct value. |
| No `highway` key | The road extractor checks foot, bicycle and pedestrian tags, in that order, and can infer a level-2 facility. Otherwise it skips the way. |

Report how much network length depends on these cases. For a levels 4–8 analysis, repeat
the calculation with `highway=road` excluded from the upper group and compare connectivity
as well as length. Inspect the original OSM tags when auditing inferred facilities, since
the extracted highway column contains the inferred value. In Lille, the matched length
tagged `highway=road` was just 35.9 m on one neighbourhood street. The appropriate rank
elsewhere remains an empirical question. See the [OSM definition of road](https://wiki.openstreetmap.org/wiki/Tag:highway%3Droad).

### Where it comes from

- The values are those of the OSM `highway` key
  ([wiki](https://wiki.openstreetmap.org/wiki/Key:highway)). Levels 4 to 8 follow the OSM order
  tertiary < secondary < primary < trunk < motorway.
- That order is close to the functional classification of roads used by road agencies (local roads,
  collectors, arterials, freeways; FHWA 2023). policosm does **not** apply those criteria, though: it only
  relabels OSM tags, which are themselves mapped differently from country to country.
- Levels 0 to 3, the grouping of the non-car ways, and the speeds in the table are policosm choices.

### What depends on it

| use | where | effect of the assumption |
|-----|-------|--------------------------|
| Extraction filter | {class}`policosm.classes.roads.Roads` (`level_lower_bound=2`, `level_upper_bound=8`) | ways of levels 0 and 1 are dropped by default, including elevators and all three stair spellings |
| Default access | {func}`policosm.utils.access.get_access` | when no rule exists for the exact `highway` value, the access table falls back to a rule per level |
| Cycling and walking safety | {mod}`policosm.utils.bicycles`, {class}`policosm.classes.roads.Roads` | the 0–3 safety scores use the level (for example "level 4–6 without a cycle lane" scores 0) |
| Simple car speeds | {func}`policosm.geoNetworks.travel_time.add_travel_time` (`mode="motorcar"`) | the speed is read from the table above (`policosm.utils.levels.France`); `maxspeed` replaces it only with `use_max_speed=True` |
| Case studies, filters | user code | network reductions such as "levels 2 to 8" |

### Known limits

- **One table for all countries.** `unclassified` is a minor public road in the UK, but a road below
  `residential` in many other places. Both get level 3.
- **Functional and physical criteria are mixed.** `service` (driveways, car-park aisles, which cars can use)
  shares level 2 with footways. `living_street` (20 km/h in France) shares level 3 and its 30 km/h speed with
  `residential`.
- **Stairs and pedestrian connectivity.** Standard OSM `highway=steps` and the aliases
  `stairs` and `stairway` share level 1. This groups stairways as difficult passages for
  general circulation. Set `level_lower_bound=1` when a walking study needs stair links,
  then evaluate access and travel time for the intended users. The Lille benchmark above
  used the earlier table at commit `0ff0cac`, which assigned `steps` to level 2.
- **The level is ordinal.** Level 6 is not "twice" level 3. Averaging or regressing on `level` as a number
  has no meaning.
- **The speeds are not measured.** The per-level speeds (`France['speeds']`) are assumptions. For comparison,
  light vehicles average 41.2 km/h by day on 50 km/h urban roads in France (ONISR 2023), below the
  50 km/h given to level 5. Calibrate them with your own observations (`speeds_by_level=`).

### Changing it

The table is a plain dictionary. Edit it before extracting, or reclassify the `highway` column afterwards:

```python
from policosm.utils import levels

levels.levels["service"] = 3       # treat service roads as local streets
levels.levels["steps"] = 2         # reproduce the legacy mapping before extraction
```

Car speeds can be replaced per call: `add_travel_time(edges, mode="motorcar", speeds_by_level={3: 25, 4: 35, ...})`.
The more detailed {func}`policosm.geoNetworks.travel_time.car_travel_time` does not use levels: it works from the
`highway` value, the legal limits and junction delays.

## Safety scores

`bicycle_safety` and `foot_safety` are policosm ordinal scales from -1 (forbidden) to 3 (separated from
traffic). They are inspired by the Level of Traffic Stress of Mekuria, Furth & Nixon (2012), but they are
not equivalent to it. Their thresholds were not calibrated on crash or route-choice data.

## References

- FHWA (2023). *Highway Functional Classification Concepts, Criteria and Procedures*, 2023 edition.
  Federal Highway Administration. https://rosap.ntl.bts.gov/view/dot/72430
- OpenStreetMap wiki, `Key:highway`. https://wiki.openstreetmap.org/wiki/Key:highway
- Mekuria, M. C., Furth, P. G. and Nixon, H. (2012). *Low-Stress Bicycling and Network Connectivity*.
  Mineta Transportation Institute Report 11-19.
  https://transweb.sjsu.edu/sites/default/files/1005-low-stress-bicycling-network-connectivity.pdf
- ONISR (2023). Observatoire national interministériel de la sécurité routière, vitesses pratiquées.
  See {mod}`policosm.geoNetworks.travel_time` for the full reference.
