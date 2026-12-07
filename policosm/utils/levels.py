#!/usr/bin/python
# -*- coding: utf-8 -*-
"""
Created in June 2016 in ComplexCity Lab

@author: github.com/fpfaende

Integer road levels (0 = not usable .. 8 = motorway) from the OSM ``highway`` tag, and
average speeds per level.

.. warning::
   The level classification is an **assumption of policosm's author** (2016), not a standard and not
   validated against observed traffic.  It groups the ``highway`` values of the OpenStreetMap wiki
   (https://wiki.openstreetmap.org/wiki/Key:highway); levels 4-8 follow the OSM order tertiary <
   secondary < primary < trunk < motorway, close to the functional classification of road agencies
   (FHWA 2023) but without applying its criteria.  Levels 0-3 and ``DEFAULT_LEVEL`` 3 for unknown values
   are policosm choices.  The level is ordinal.  It drives the extraction filter, default access,
   safety scores and the simple car speeds: see the "Modelling assumptions" page of the documentation
   for its uses and known limits (stairs are excluded at the default lower bound, one
   table for all countries, ``service`` grouped with footways).

``France['speeds']`` are policosm defaults (assumptions, not published values): walking 3-5 km/h
on levels 0-2 (comfortable adult walking is 4.8 km/h, Bohannon & Andrews 2011, slowed on stairs
and unusable ways) and urban car speeds on levels 3-8.  Calibrate them with observed speeds.

References
----------
- FHWA (2023). *Highway Functional Classification Concepts, Criteria and Procedures*, 2023 edition.
  Federal Highway Administration. https://rosap.ntl.bts.gov/view/dot/72430
- Bohannon, R. W. and Andrews, A. W. (2011). Normal walking speed: a descriptive meta-analysis.
  *Physiotherapy* 97(3), 182-189. https://doi.org/10.1016/j.physio.2010.12.004
"""

import logging

logger = logging.getLogger(__name__)

DEFAULT_LEVEL = 3
_unknown_highways: set = set()


def get_level(highway: str) -> int:
    """
    Integer level (0 = not a usable road .. 8 = motorway) of an OSM ``highway`` value.

    Unknown values default to 3 (residential-like); a warning is logged once
    per unknown value.
    """
    level = levels.get(highway)
    if level is None:
        if highway not in _unknown_highways:
            _unknown_highways.add(highway)
            logger.warning('level not found for tag highway=%s, default to %d', highway, DEFAULT_LEVEL)
        return DEFAULT_LEVEL
    return level


levels_readable = {'levels': [
    {0: ['construction', 'demolished', 'raceway', 'abandoned', 'disused', 'foo', 'no','projected', 'planned','proposed','razed','dismantled','historic']},
    {1: ['steps', 'stairway', 'stairs',  'elevator', 'corridor', 'hallway', 'slide']},
    {2: ['services', 'bus', 'busway', 'bus_guideway', 'access', 'bus_stop', 'via_ferrata', 'access_ramp', 'emergency_access_point', 'emergency_bay','service', 'footway',
         'traffic_island', 'virtual', 'cyleway', 'cycleway', 'byway', 'path', 'track', 'pedestrian',
         'platform', 'bridleway', 'rest_area', 'escape', 'footway']
     },
    {3: ['residential', 'yes', 'unclassified', 'crossing', 'unknown',
         'bridge', 'lane', 'ford', 'psv', 'living_street','alley']
     },
    {4: ['tertiary', 'tertiary_link', 'turning_circle', 'road', 'roundabout', 'ice_road']},
    {5: ['secondary', 'secondary_link']},
    {6: ['primary', 'primary_link']},
    {7: ['trunk', 'trunk_link']},
    {8: ['motorway', 'motorway_link','ramp']}
], 'public_transport': [
    {0: 'Buses'},  # PSV lanes, busway, bus guideway, routes, stops, platform, stations
    {1: 'Trolleybuses'},  # Routes, wires, stops
    {2: 'Trains'},  # Tracks, railway routes, train routes, halt, stations
    {3: 'Light rail'},  # Tracks, routes, stations
    {4: 'Metros'},  # Tracks, routes, stations, entrances
    {5: 'Trams'},  # Tracks, routes, stops
    {6: 'Aerialways'},  # cable car, gondola, chair lift, drag lift, zip line, stations, pylons
    {7: 'Ferries'},  # Shipping lanes, routes, ports, docks
    {8: 'Flights'}  # Runways, taxiways, aprons, terminals, aerodromes, hangars, heliports, helipads
]
}

levels = {}
for level_dict in levels_readable['levels']:
    for level, highway_tags in level_dict.items():
        for highway_tag in highway_tags:
            levels[highway_tag] = level

# policosm defaults (assumptions), see the module documentation
France = {'speeds': {
    0: 3.0,
    1: 4.0,
    2: 5.0,
    3: 30.0,
    4: 40.0,
    5: 50.0,
    6: 70.0,
    7: 81.0,
    8: 110.0
}
}
