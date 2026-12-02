"""
Parsers turning raw OpenStreetMap way tags into typed road attributes.

Every function is pure: the ``tags`` dict given by the caller is never
modified.

* :func:`get_one_way` – one-way flag and reversed direction
* :func:`get_lanes` – number of lanes
* :func:`get_width_from_tag` / :func:`get_width` – carriage way width in metres
* :func:`get_foot` – pedestrian access and safety level
* :func:`get_max_speed` – maximum speed in km/h (numbers, mph, zone codes)
"""

from __future__ import annotations

import logging
import re

from policosm.utils.access import get_access

logger = logging.getLogger(__name__)

__all__ = ['get_width_from_tag', 'get_width', 'get_one_way', 'get_lanes', 'get_foot', 'get_max_speed',
           'parse_max_speed', 'MAX_SPEED_ZONES']

TRUE_VALUES = frozenset({'yes', 'true', '1', 'designated', 'permissive', 'official'})
FALSE_VALUES = frozenset({'no', 'false', '0', 'none'})
DENIED_VALUES = frozenset({'no', 'private', 'use_sidepath'})

# --------------------------------------------------------------------------------------------- width

_UNITS_TO_M = {
    '': 1.0, 'm': 1.0, 'meter': 1.0, 'meters': 1.0, 'metre': 1.0, 'metres': 1.0, 'mtr': 1.0, 'mtrs': 1.0,
    'mt': 1.0, 'mts': 1.0, 'mr': 1.0, 'ms': 1.0,
    'cm': 0.01, 'km': 1000.0,
    'ft': 0.3048, 'feet': 0.3048, 'foot': 0.3048, "'": 0.3048,
    'in': 0.0254, 'inch': 0.0254, 'inches': 0.0254, '"': 0.0254,
}
_NUMBER = r'(?:\d+(?:\.\d*)?|\.\d+)'
_WIDTH_RE = re.compile(rf'^({_NUMBER})\s*([a-z\'"]*)$')
_FEET_INCHES_RE = re.compile(rf'^({_NUMBER})\s*\'\s*({_NUMBER})\s*"?$')
_RANGE_RE = re.compile(rf'{_NUMBER}\s*(?:-|to|bis|~)\s*{_NUMBER}')


def get_width_from_tag(width) -> float | None:
    """
    Parse an OSM ``width`` value into metres.

    Accepts ``'3'``, ``'3.5 m'``, ``'3,5'``, ``'2.5mtr'``, ``'12 ft'``,
    ``"10'"``, ``"10'6\\""``, ``'350 cm'``...  Ranges (``'3-4'``, ``'3 to 4'``),
    unknown units and non positive values return ``None``.
    """
    if width is None:
        return None
    text = str(width).strip().lower().replace(',', '.')
    if not text or _RANGE_RE.search(text):
        return None
    match = _FEET_INCHES_RE.match(text)
    if match:
        value = float(match.group(1)) * 0.3048 + float(match.group(2)) * 0.0254
    else:
        match = _WIDTH_RE.match(text)
        if not match or match.group(2) not in _UNITS_TO_M:
            return None
        value = float(match.group(1)) * _UNITS_TO_M[match.group(2)]
    return value if value > 0 else None


def get_width(tags: dict, lanes: float, level: int, country_iso3: str) -> float:
    """
    Width of the carriage way in metres.

    The ``width`` tag is used when it parses to a plausible value (0 < w <=
    100 m); otherwise ``lanes`` times a lane width depending on the country
    and level (3.7 m on large US roads, 3.5 m on large German roads, 1.5 m
    for paths and 3.0 m elsewhere).
    """
    parsed = get_width_from_tag(tags.get('width'))
    if parsed is not None and parsed <= 100.0:
        return float(parsed)
    if country_iso3 == 'usa' and level > 6:
        return 3.7 * lanes
    if country_iso3 == 'deu' and level > 4:
        return 3.5 * lanes
    if level < 3:
        return 1.5 * lanes
    return 3.0 * lanes


# --------------------------------------------------------------------------------------------- one way

def get_one_way(tags: dict, highway: str) -> tuple[bool, bool, dict]:
    """
    Decide whether a way is one-way.

    Returns
    -------
    tuple
        ``(one_way, reversed, normalised_tags)``: ``reversed`` is True when
        the allowed direction is against the node order (``oneway=-1``).
        ``normalised_tags`` is a copy of *tags* with ``oneway`` normalised to
        ``yes``/``no`` when it was given or implied.
    """
    tags = dict(tags)
    one_way = tags.get('oneway')
    if one_way is not None:
        value = str(one_way).strip().lower()
        if value in ('yes', 'true', '1'):
            tags['oneway'] = 'yes'
            return True, False, tags
        if value in ('-1', 'reverse'):
            return True, True, tags
        if value in ('no', 'false', '0', 'reversible', 'alternating'):
            tags['oneway'] = 'no'
            return False, False, tags
        logger.debug('unknown oneway value %r ignored', one_way)

    if tags.get('junction') in ('roundabout', 'circular') or highway == 'motorway':
        tags['oneway'] = 'yes'
        return True, False, tags
    return False, False, tags


# --------------------------------------------------------------------------------------------- lanes

_LANES_RE = re.compile(_NUMBER)


def get_lanes(tags: dict, level: int, oneway: bool) -> float:
    """
    Number of lanes.

    The first number of the ``lanes`` tag is used (``'2;3'`` gives 2); when
    it is missing or invalid the default depends on the level: 2 lanes for
    two-way roads of level 3-6 and for level >= 7, 1 otherwise.
    """
    raw = tags.get('lanes')
    if raw is not None:
        match = _LANES_RE.search(str(raw).replace(',', '.'))
        if match:
            value = float(match.group(0))
            if value > 0:
                return value
        logger.debug('invalid lanes value %r, using level default', raw)
    if 3 <= level <= 6:
        return 1.0 if oneway else 2.0
    if level >= 7:
        return 2.0
    return 1.0


# --------------------------------------------------------------------------------------------- foot

def _has_sidewalk(tags: dict) -> bool:
    for key in ('sidewalk', 'sidewalk:both', 'sidewalk:left', 'sidewalk:right'):
        value = tags.get(key)
        if value is not None and str(value).lower() not in FALSE_VALUES | {'separate'}:
            return True
    return False


def get_foot(tags: dict, highway: str, level: int, country_iso3: str) -> tuple[bool, int]:
    """
    Pedestrian access and safety of a way.

    Access comes, in order of precedence, from ``foot``, ``footway`` /
    ``pedestrian``, ``access`` and finally the country default table.

    Returns
    -------
    tuple
        ``(foot, safety)`` where safety is

        * -1 not allowed
        * 0 no sidewalk on a large road
        * 1 sidewalk, or small road
        * 2 shared space (path, track, pedestrian street, stairs)
        * 3 designated / segregated footway
    """
    foot_tag = str(tags.get('foot', '')).lower()
    access_tag = str(tags.get('access', '')).lower()
    if foot_tag in DENIED_VALUES:
        foot = False
    elif foot_tag in TRUE_VALUES or str(tags.get('footway', '')).lower() in TRUE_VALUES \
            or str(tags.get('pedestrian', '')).lower() in TRUE_VALUES:
        foot = True
    elif access_tag in DENIED_VALUES:
        foot = False
    elif access_tag in TRUE_VALUES | {'unknown'}:
        foot = True
    else:
        foot = get_access(country_iso3, highway, 'foot')

    if not foot:
        return False, -1

    segregated_or_designated = tags.get('segregated') == 'yes' or foot_tag == 'designated'
    if highway in ('pedestrian', 'path'):
        return True, 3 if segregated_or_designated else 2
    if highway in ('cycleway', 'bicycle'):
        return True, 3 if segregated_or_designated else 1
    if highway == 'footway':
        return True, 3
    if highway in ('track', 'living_street'):
        return True, 2
    if _has_sidewalk(tags):
        return True, 1
    if level < 2:
        return True, 2
    if level < 4:
        return True, 1
    return True, 0


# --------------------------------------------------------------------------------------------- speed

#: implicit speed limits in km/h for ``maxspeed`` zone values (``CC:type``)
MAX_SPEED_ZONES = {
    'urban': 50, 'rural': 90, 'motorway': 130, 'trunk': 110, 'living_street': 20, 'walk': 6,
    'zone20': 20, 'zone30': 30, 'zone:20': 20, 'zone:30': 30, 'bicycle_road': 30, 'pedestrian_zone': 6,
    'fr:urban': 50, 'fr:rural': 80, 'fr:motorway': 130, 'fr:zone30': 30, 'fr:walk': 6,
    'de:urban': 50, 'de:rural': 100, 'de:living_street': 7, 'de:zone30': 30,
    'be:urban': 50, 'be:rural': 70, 'be:motorway': 120, 'it:urban': 50, 'it:rural': 90, 'it:motorway': 130,
    'es:urban': 50, 'es:rural': 90, 'es:motorway': 120, 'ch:urban': 50, 'ch:rural': 80, 'ch:motorway': 120,
    'at:urban': 50, 'at:rural': 100, 'at:motorway': 130, 'nl:urban': 50, 'nl:rural': 80, 'nl:motorway': 130,
    'gb:nsl_single': 97, 'gb:nsl_dual': 113, 'gb:motorway': 113, 'gb:nsl_restricted': 48,
    'ru:urban': 60, 'ru:rural': 90, 'ru:motorway': 110, 'cn:urban': 50, 'cn:rural': 70, 'cn:motorway': 120,
}

_SPEED_RE = re.compile(rf'^({_NUMBER})\s*(km/h|kmh|kph|mph|knots)?$')


def parse_max_speed(value) -> int:
    """
    Parse one ``maxspeed`` value into km/h.

    ``'50'``, ``'30 mph'``, ``'walk'``, ``'FR:urban'``, ``'FR:30'``, ``'zone30'``.  Several
    values separated by ``;`` keep the first one.  ``'none'``, ``'signals'``,
    ``'variable'`` and unparsable values return -1 (unknown).
    """
    if value is None:
        return -1
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(round(value)) if value > 0 else -1
    text = str(value).strip().lower().split(';')[0].strip().replace(',', '.')
    match = _SPEED_RE.match(text)
    if match:
        speed = float(match.group(1))
        unit = match.group(2)
        if unit == 'mph':
            speed *= 1.609344
        elif unit == 'knots':
            speed *= 1.852
        return int(round(speed)) if speed > 0 else -1
    if text in MAX_SPEED_ZONES:
        return MAX_SPEED_ZONES[text]
    if ':' in text:
        zone = text.split(':', 1)[1]
        if zone in MAX_SPEED_ZONES:
            return MAX_SPEED_ZONES[zone]
        if _SPEED_RE.match(zone):  # 'FR:30'
            return parse_max_speed(zone)
    return -1


def get_max_speed(tags: dict) -> int:
    """
    Maximum speed in km/h of a way, -1 when unknown.

    Reads ``maxspeed`` and falls back to ``zone:maxspeed`` / ``maxspeed:type``
    / ``source:maxspeed`` zone values (``FR:urban``...).
    """
    for key in ('maxspeed', 'zone:maxspeed', 'maxspeed:type', 'source:maxspeed'):
        if key in tags:
            speed = parse_max_speed(tags[key])
            if speed != -1:
                return speed
    return -1
