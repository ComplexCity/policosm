"""
Command line interface: extract a road network from an OSM file.

    python -m policosm city.osm.pbf -o city-roads.gpkg --directed --country fra --simplify

The output format follows the extension of ``--output``:

* ``.gpkg``: layers ``edges`` and ``nodes`` in one GeoPackage
* ``.parquet``: edges, plus nodes in ``<name>-nodes.parquet``
* ``.geojson``: edges, plus nodes in ``<name>-nodes.geojson``
* ``.graphml``: a networkx graph (geometries stored as WKT)
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

import geopandas as gpd

logger = logging.getLogger('policosm')

FORMATS = ('.gpkg', '.parquet', '.geojson', '.graphml')


def build_parser() -> argparse.ArgumentParser:
    """Argument parser of the ``policosm`` command."""
    parser = argparse.ArgumentParser(prog='policosm', description='Extract road networks from your osm file',
                                     epilog='City wide extracts can take a few minutes.')
    parser.add_argument('osm_file', help='your .osm, .osm.pbf or .osm.bz2 source file')
    parser.add_argument('-o', '--output', default='roads.gpkg',
                        help='destination file; format from the extension: ' + ', '.join(FORMATS))
    parser.add_argument('-d', '--directed', action='store_true', help='one arc per allowed direction')
    parser.add_argument('-c', '--country', default='zzz', help='ISO 3166-1 alpha-3 country code (default: zzz)')
    parser.add_argument('-s', '--simplify', action='store_true', help='merge degree-2 chains into single edges')
    parser.add_argument('-e', '--epsg', type=int, default=None,
                        help='output CRS (default: most accurate metric projection)')
    parser.add_argument('--wgs84', action='store_true', help='keep longitude/latitude coordinates (EPSG:4326)')
    parser.add_argument('--levels', type=int, nargs=2, default=(2, 8), metavar=('LOW', 'HIGH'),
                        help='road levels kept, 0 (construction) .. 8 (motorway); default 2 8')
    parser.add_argument('-v', '--verbose', action='store_true', help='display processing information')
    return parser


def write_network(edges: gpd.GeoDataFrame, nodes: gpd.GeoDataFrame, output: str | Path,
                  directed: bool = False) -> list[Path]:
    """
    Write *edges* and *nodes* to *output*; the format follows its extension.

    Delegates to :func:`policosm.readwrite.io.write_network` (list columns
    such as ``path`` are JSON-encoded where the format needs it).  *directed*
    is kept for backward compatibility: every row of the edge table is
    already an arc in directed extracts.

    Returns
    -------
    list of pathlib.Path
        Files written.
    """
    from policosm.readwrite.io import write_network as _write

    output = Path(output)
    if output.suffix.lower() not in FORMATS:
        raise ValueError(f'unsupported output extension {output.suffix!r}; use one of {FORMATS}')
    return _write(edges, output, nodes)


def _enable_verbose() -> None:
    """Send INFO messages of the ``policosm`` loggers to stderr (root logger untouched)."""
    logger.setLevel(logging.INFO)
    if not any(getattr(h, '_policosm_cli', False) for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
        handler._policosm_cli = True
        logger.addHandler(handler)


def main(argv: list[str] | None = None) -> int:
    """Entry point of ``python -m policosm`` / ``policosm``; returns the exit code."""
    args = build_parser().parse_args(argv)
    if args.verbose:
        _enable_verbose()
    if Path(args.output).suffix.lower() not in FORMATS:
        print(f'policosm: unsupported output extension for {args.output}; use one of {FORMATS}', file=sys.stderr)
        return 2
    if not Path(args.osm_file).exists():
        print(f'policosm: {args.osm_file} does not exist', file=sys.stderr)
        return 2

    from policosm.extractors.roads import roads_network

    start = time.perf_counter()
    logger.info('parsing %s', args.osm_file)
    edges, nodes = roads_network(args.osm_file, directed=args.directed, country_iso3=args.country,
                                 simplify=args.simplify, project_to_meters=not args.wgs84, epsg=args.epsg,
                                 level_bounds=tuple(args.levels))
    logger.info('%d edges, %d nodes', len(edges), len(nodes))
    written = write_network(edges, nodes, args.output, directed=args.directed)
    logger.info('wrote %s in %.1f s', ', '.join(map(str, written)), time.perf_counter() - start)
    return 0


if __name__ == '__main__':  # pragma: no cover
    sys.exit(main())
