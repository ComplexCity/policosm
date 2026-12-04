"""
Roads: an osmium handler turning OSM ways into a road network edge table.

Every pair of consecutive nodes of a usable way becomes one edge
(``<way id>-<i>``).  Attributes are derived from the tags with the parsers of
:mod:`policosm.utils.tags`, :mod:`policosm.utils.bicycles` and
:mod:`policosm.utils.access`.

Edge table (``Roads.dfe``), indexed by ``osm_id``:

=========================  ====================================================
``u``, ``v``               OSM node ids (the edge goes from u to v)
``highway``                OSM highway value (or inferred from foot/bicycle)
``one_way``                bool
``level``                  0..8 road level (:mod:`policosm.utils.levels`)
``lanes``, ``width``       number of lanes, width in metres
``bicycle``                bool, cycling allowed in this direction
``bicycle_safety``         -1 (forbidden) .. 3 (separated track)
``foot``, ``foot_safety``  pedestrian access and safety (-1 .. 3)
``max_speed``              km/h, -1 when unknown
``motorcar``               bool
``geometry``               LineString u -> v
=========================  ====================================================

Directed networks (``directed=True``) get one arc per allowed direction:
``<id>`` follows the allowed direction, ``<id>-r`` is the reverse arc of a
two-way street, ``<id>-b`` a contraflow cycle arc and ``<id>-f`` a contraflow
foot arc along a one-way street.

Node table (``Roads.dfv``), indexed by ``osm_id``: ``longitude``,
``latitude`` (WGS84 degrees), ``control`` (traffic control on the node:
``traffic_signals``, ``stop``, ``give_way``, ``mini_roundabout`` or None,
see :func:`traffic_control`) and the Point geometry in the output CRS.  Only
nodes used by roads are kept.

Created in February 2017 in ComplexCity Lab, @author: github.com/fpfaende
"""

from __future__ import annotations

import logging

import geopandas as gpd
import numpy as np
import osmium
import pandas as pd
import shapely

from policosm.utils.access import get_access
from policosm.utils.bicycles import get_bicycle
from policosm.utils.levels import get_level
from policosm.utils.projections import get_most_accurate_epsg
from policosm.utils.tags import (  # noqa: F401  (re-exported for backward compatibility)
    DENIED_VALUES,
    TRUE_VALUES,
    get_foot,
    get_lanes,
    get_max_speed,
    get_one_way,
    get_width,
    get_width_from_tag,
)

logger = logging.getLogger(__name__)

EDGE_COLUMNS = ['osm_id', 'u', 'v', 'highway', 'one_way', 'level', 'lanes', 'width', 'bicycle',
                'bicycle_safety', 'foot', 'foot_safety', 'max_speed', 'motorcar', 'bridge', 'tunnel']
_EDGE_DTYPES = {'bridge': 'bool', 'tunnel': 'bool', 'u': 'int64', 'v': 'int64', 'highway': 'object', 'one_way': 'bool', 'level': 'int64',
                'lanes': 'float64', 'width': 'float64', 'bicycle': 'bool', 'bicycle_safety': 'int64',
                'foot': 'bool', 'foot_safety': 'int64', 'max_speed': 'int64', 'motorcar': 'bool'}

#: node ``highway`` values kept as traffic controls (they slow cars down, see
#: :func:`policosm.geoNetworks.travel_time.car_travel_time`)
TRAFFIC_CONTROLS = ('traffic_signals', 'stop', 'give_way', 'mini_roundabout')

CONTRAFLOW_CYCLE_SPEED = 30
CONTRAFLOW_FOOT_SPEED = 6


def resolve_highway(tags: dict) -> str | None:
    """
    Highway value of a way, inferring it for ways without ``highway`` tag.

    ``foot=yes`` gives ``pedestrian``, ``bicycle=yes|designated`` gives
    ``cycleway`` and ``pedestrian=yes`` gives ``footway``.  Returns None when
    the way is not a road.
    """
    highway = tags.get('highway')
    if highway is not None:
        return highway
    if tags.get('foot') in ('yes', 'true', '1', 'designated'):
        return 'pedestrian'
    if tags.get('bicycle') in ('yes', 'true', '1', 'designated'):
        return 'cycleway'
    if tags.get('pedestrian') in ('yes', 'true', '1'):
        return 'footway'
    return None


def get_structure(tags: dict) -> tuple[bool, bool]:
    """
    ``(bridge, tunnel)`` flags of a way: such ways do not follow the terrain (see
    :func:`policosm.geoNetworks.grades.add_grades`).

    Any ``bridge`` value but ``no`` is a bridge; any ``tunnel`` value but ``no`` and ``building_passage`` (a
    passage at street level under a building) is a tunnel.
    """
    bridge = tags.get('bridge', 'no') not in ('no', 'false', '0')
    tunnel = tags.get('tunnel', 'no') not in ('no', 'false', '0', 'building_passage')
    return bridge, tunnel


def traffic_control(tags) -> str | None:
    """
    Traffic control of an OSM node, or None.

    ``highway=traffic_signals|stop|give_way|mini_roundabout`` give their
    value; a pedestrian crossing with lights (``crossing=traffic_signals``)
    is a ``traffic_signals`` for cars too.
    """
    highway = tags.get('highway')
    if highway in TRAFFIC_CONTROLS:
        return highway
    if tags.get('crossing') == 'traffic_signals' or tags.get('crossing:signals') == 'yes':
        return 'traffic_signals'
    return None


def get_motorcar(tags: dict, highway: str, country_iso3: str) -> bool:
    """Motor car access: explicit ``motorcar`` / ``motor_vehicle`` / ``access`` tags, else the country default."""
    for key in ('motorcar', 'motor_vehicle', 'vehicle', 'access'):
        value = tags.get(key)
        if value in DENIED_VALUES:
            return False
        if value in TRUE_VALUES and key != 'access':
            return True
    return get_access(country_iso3, highway, 'motorcar')


class Roads(osmium.SimpleHandler):
    """
    Osmium handler collecting road segments.

    Parameters
    ----------
    directed : bool
        Produce one arc per allowed direction instead of one undirected edge.
    country_iso3 : str
        ISO 3166-1 alpha-3 code driving the access, width and cycling rules
        (``'zzz'`` = worldwide defaults).
    level_upper_bound, level_lower_bound : int
        Keep ways whose level is within the bounds (default 2..8: excludes
        construction, stairs and corridors).
    epsg : int
        CRS of the input coordinates (OSM is always 4326).

    Examples
    --------
    >>> roads = Roads(directed=True, country_iso3='fra')
    >>> roads.apply_file('city.osm.pbf')          # locations=True by default
    >>> edges, nodes = roads.osm_to_dataframes()  # projected in metres
    """

    def __init__(self, directed: bool = False, country_iso3: str = 'zzz', level_upper_bound: int = 8,
                 level_lower_bound: int = 2, epsg: int = 4326):
        super().__init__()
        self.directed = directed
        self.country_iso3 = country_iso3
        self.projection = epsg
        self.level_upper_bound = level_upper_bound
        self.level_lower_bound = level_lower_bound

        self.edges_tuples: list[tuple] = []
        self.node_coordinates: dict[int, tuple[float, float]] = {}
        self.node_controls: dict[int, str] = {}
        self.skipped_locations = 0

        self.dfv: gpd.GeoDataFrame | None = None
        self.dfe: gpd.GeoDataFrame | None = None

    # ------------------------------------------------------------------ osmium callbacks

    def apply_file(self, filename, locations: bool = True, idx: str = 'flex_mem'):
        """Parse *filename*; node locations are resolved by default (required to build geometries)."""
        return super().apply_file(str(filename), locations, idx)

    def node(self, n) -> None:
        tags = n.tags
        if 'highway' in tags or 'crossing' in tags:
            control = traffic_control(tags)
            if control is not None:
                self.node_controls[n.id] = control

    def way(self, w) -> None:
        tags = {tag.k: tag.v for tag in w.tags}
        self.add_way(w.id, tags, self._way_nodes(w))

    def _way_nodes(self, w) -> list[tuple[int, float, float]]:
        nodes = []
        for n in w.nodes:
            try:
                location = n.location
                if not location.valid():
                    raise osmium.InvalidLocationError('invalid location')
                nodes.append((n.ref, location.lon, location.lat))
            except osmium.InvalidLocationError:
                self.skipped_locations += 1
        return nodes

    # ------------------------------------------------------------------ pure python core

    def way_attributes(self, tags: dict) -> dict | None:
        """
        Compute the attributes of a way from its tags.

        Returns None when the way is not a road or its level is out of bounds.
        """
        highway = resolve_highway(tags)
        if highway is None:
            return None
        tags = dict(tags, highway=highway)
        level = get_level(highway)
        if level > self.level_upper_bound or level < self.level_lower_bound:
            return None
        one_way, reversed_way, tags = get_one_way(tags, highway)
        lanes = get_lanes(tags, level, one_way)
        bicycle_forward, bicycle_backward, safety_forward, safety_backward = get_bicycle(tags, level,
                                                                                       self.country_iso3)
        foot, foot_safety = get_foot(tags, highway, level, self.country_iso3)
        return {
            'highway': highway, 'one_way': one_way, 'reversed': reversed_way, 'level': level, 'lanes': lanes,
            'width': get_width(tags, lanes, level, self.country_iso3),
            'bicycle_forward': bool(bicycle_forward), 'bicycle_backward': bool(bicycle_backward),
            'bicycle_safety_forward': int(safety_forward), 'bicycle_safety_backward': int(safety_backward),
            'foot': foot, 'foot_safety': foot_safety, 'max_speed': get_max_speed(tags),
            'motorcar': get_motorcar(tags, highway, self.country_iso3),
            'structure': get_structure(tags),
        }

    def add_way(self, way_id: int, tags: dict, nodes: list[tuple[int, float, float]]) -> None:
        """
        Add the segments of one way.

        Parameters
        ----------
        way_id : int
        tags : dict
            OSM tags of the way (not modified).
        nodes : list of (node_id, lon, lat)
            Ordered nodes with valid locations.
        """
        if len(nodes) < 2:
            return
        a = self.way_attributes(tags)
        if a is None:
            return
        for ref, lon, lat in nodes:
            self.node_coordinates[ref] = (lon, lat)

        def row(osm_id, u, v, bicycle, bicycle_safety):
            return (osm_id, u, v, a['highway'], a['one_way'], a['level'], a['lanes'], a['width'], bicycle,
                    bicycle_safety, a['foot'], a['foot_safety'], a['max_speed'], a['motorcar'], *a['structure'])

        cycle_level, foot_level = get_level('cycleway'), get_level('footway')
        for i in range(len(nodes) - 1):
            u, v = nodes[i][0], nodes[i + 1][0]
            if u == v:
                continue
            osm_id = f'{way_id}-{i}'
            if not self.directed:
                self.edges_tuples.append(row(osm_id, u, v, a['bicycle_forward'] or a['bicycle_backward'],
                                             max(a['bicycle_safety_forward'], a['bicycle_safety_backward'])))
                continue
            if not a['one_way']:
                self.edges_tuples.append(row(osm_id, u, v, a['bicycle_forward'], a['bicycle_safety_forward']))
                self.edges_tuples.append(row(osm_id + '-r', v, u, a['bicycle_backward'],
                                             a['bicycle_safety_backward']))
                continue
            # one way: main arc in the allowed direction, contraflow cycle and foot arcs
            if a['reversed']:
                main = (v, u, a['bicycle_backward'], a['bicycle_safety_backward'])
                contra = (u, v, a['bicycle_forward'], a['bicycle_safety_forward'])
            else:
                main = (u, v, a['bicycle_forward'], a['bicycle_safety_forward'])
                contra = (v, u, a['bicycle_backward'], a['bicycle_safety_backward'])
            self.edges_tuples.append(row(osm_id, *main))
            if contra[2]:
                self.edges_tuples.append((osm_id + '-b', contra[0], contra[1], 'cycleway', True, cycle_level, 1.0,
                                          1.5, True, contra[3], False, -1, CONTRAFLOW_CYCLE_SPEED, False,
                                          *a['structure']))
            if a['foot']:
                self.edges_tuples.append((osm_id + '-f', contra[0], contra[1], 'footway', True, foot_level, 1.0,
                                          1.5, False, -1, True, a['foot_safety'], CONTRAFLOW_FOOT_SPEED, False,
                                          *a['structure']))

    # ------------------------------------------------------------------ tables

    def osm_to_dataframes(self, project_to_meters: bool = True,
                          project_overwrite_epsg: int | None = None) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
        """
        Build the edge (``self.dfe``) and node (``self.dfv``) GeoDataFrames.

        Parameters
        ----------
        project_to_meters : bool
            Project geometries to a metric CRS (``self.projection`` is updated).
        project_overwrite_epsg : int, optional
            Metric CRS to use instead of the automatic choice of
            :func:`policosm.utils.projections.get_most_accurate_epsg` (taken at
            the centre of the extract).

        Returns
        -------
        tuple
            ``(edges, nodes)``, also stored in ``self.dfe`` and ``self.dfv``.
        """
        source_crs = f'EPSG:{self.projection}'
        ids = np.fromiter(self.node_coordinates.keys(), dtype=np.int64, count=len(self.node_coordinates))
        coords = np.array(list(self.node_coordinates.values()), dtype=float).reshape(-1, 2)
        nodes = pd.DataFrame({'longitude': coords[:, 0], 'latitude': coords[:, 1]},
                             index=pd.Index(ids, name='osm_id'))
        nodes['control'] = pd.Series(nodes.index.map(self.node_controls), index=nodes.index, dtype=object)
        nodes['control'] = nodes['control'].where(nodes['control'].notna(), None)
        dfv = gpd.GeoDataFrame(nodes, geometry=gpd.points_from_xy(nodes.longitude, nodes.latitude), crs=source_crs)

        if project_to_meters and len(dfv):
            if project_overwrite_epsg is not None:
                self.projection = int(project_overwrite_epsg)
            else:
                minx, miny, maxx, maxy = dfv.total_bounds
                self.projection = get_most_accurate_epsg(((minx + maxx) / 2.0, (miny + maxy) / 2.0))
                logger.debug('projection chosen for the extract: EPSG:%s', self.projection)
            dfv = dfv.to_crs(f'EPSG:{self.projection}')
        elif project_to_meters and project_overwrite_epsg is not None:
            self.projection = int(project_overwrite_epsg)
            dfv = dfv.set_crs(f'EPSG:{self.projection}', allow_override=True)
        self.dfv = dfv

        edges = pd.DataFrame.from_records(self.edges_tuples, columns=EDGE_COLUMNS).astype(_EDGE_DTYPES)
        edges = edges.set_index('osm_id')
        if len(edges):
            xs = pd.Series(shapely.get_x(dfv.geometry.to_numpy()), index=dfv.index)
            ys = pd.Series(shapely.get_y(dfv.geometry.to_numpy()), index=dfv.index)
            u, v = edges['u'].to_numpy(), edges['v'].to_numpy()
            line_coords = np.stack([np.column_stack([xs.reindex(u).to_numpy(), ys.reindex(u).to_numpy()]),
                                    np.column_stack([xs.reindex(v).to_numpy(), ys.reindex(v).to_numpy()])], axis=1)
            geometry = shapely.linestrings(line_coords)
        else:
            geometry = []
            logger.info('this extract contains no roads')
        edges['layer'] = 'road'  # see policosm.geoNetworks.layers
        self.dfe = gpd.GeoDataFrame(edges, geometry=geometry, crs=dfv.crs)
        return self.dfe, self.dfv

    def processing_simplify(self) -> gpd.GeoDataFrame:
        """
        Merge chains of degree-2 nodes into single edges (see :mod:`policosm.geoNetworks.simplify`).

        The edge table becomes indexed by ``edge_id`` with a ``path`` column
        listing the merged node ids.  Call :meth:`osm_to_dataframes` first.
        """
        if self.dfe is None:
            raise RuntimeError('call osm_to_dataframes() before processing_simplify()')
        from policosm.geoNetworks.simplify import simplify_directed_as_dataframe, simplify_undirected_as_dataframe

        if len(self.dfe) > 100_000:
            logger.info('simplifying %d edges, this can take a while', len(self.dfe))
        simplify = simplify_directed_as_dataframe if self.directed else simplify_undirected_as_dataframe
        crs = self.dfe.crs
        self.dfe = simplify(self.dfe)
        if self.dfe.crs is None and crs is not None:
            self.dfe = self.dfe.set_crs(crs)
        return self.dfe

    # ------------------------------------------------------------------ filters

    def _filter(self, column: str) -> gpd.GeoDataFrame:
        if self.dfe is None:
            raise RuntimeError('call osm_to_dataframes() first')
        return self.dfe.loc[self.dfe[column].astype(bool)]

    def motorcar_ways_only(self) -> gpd.GeoDataFrame:
        """Edges where motor cars are allowed."""
        return self._filter('motorcar')

    def motocar_ways_only(self) -> gpd.GeoDataFrame:
        """Deprecated misspelled alias of :meth:`motorcar_ways_only`."""
        return self.motorcar_ways_only()

    def bicycle_ways_only(self) -> gpd.GeoDataFrame:
        """Edges where cycling is allowed."""
        return self._filter('bicycle')

    def foot_ways_only(self) -> gpd.GeoDataFrame:
        """Edges where walking is allowed."""
        return self._filter('foot')
