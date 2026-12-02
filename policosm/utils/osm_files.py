"""
Helpers to read OSM files robustly with osmium.

Area assembly (buildings, parks, multipolygons) in osmium requires the file
to be sorted by type then id.  Extracts saved by JOSM or other editors are
often not sorted; :func:`apply_with_areas` transparently retries on a sorted
temporary copy.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

import osmium

logger = logging.getLogger(__name__)

__all__ = ['sorted_copy', 'apply_with_areas']


class _Collector(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.nodes, self.ways, self.relations = [], [], []

    def node(self, n):
        self.nodes.append(n.replace(tags=dict(n.tags)))

    def way(self, w):
        self.ways.append(w.replace(tags=dict(w.tags), nodes=[n.ref for n in w.nodes]))

    def relation(self, r):
        self.relations.append(r.replace(tags=dict(r.tags), members=[(m.type, m.ref, m.role) for m in r.members]))


def sorted_copy(filename: str | os.PathLike, destination: str | os.PathLike) -> Path:
    """
    Write a copy of *filename* sorted by object type then id.

    The whole file is loaded in memory: meant for small extracts only (large
    PBF files from Geofabrik or osmium-tool are already sorted).

    Parameters
    ----------
    filename : path
        Input ``.osm``, ``.osm.pbf``... file.
    destination : path
        Output file; the format follows its extension. Overwritten if it exists.

    Returns
    -------
    pathlib.Path
        *destination*.
    """
    destination = Path(destination)
    collector = _Collector()
    collector.apply_file(str(filename))
    if destination.exists():
        destination.unlink()
    writer = osmium.SimpleWriter(str(destination))
    try:
        for node in sorted(collector.nodes, key=lambda o: o.id):
            writer.add_node(node)
        for way in sorted(collector.ways, key=lambda o: o.id):
            writer.add_way(way)
        for relation in sorted(collector.relations, key=lambda o: o.id):
            writer.add_relation(relation)
    finally:
        writer.close()
    return destination


def apply_with_areas(handler: osmium.SimpleHandler, filename: str | os.PathLike, reset=None) -> None:
    """
    Run *handler* (which implements ``area()``) on *filename*.

    When osmium refuses an unsorted file, *reset* (a callable clearing the
    handler state) is called and the handler is re-run on a sorted temporary
    copy.
    """
    try:
        handler.apply_file(str(filename), locations=True)
        return
    except RuntimeError as error:
        if 'out of order' not in str(error):
            raise
        logger.info('%s is not sorted (%s); retrying on a sorted copy', filename, error)
    if reset is not None:
        reset()
    with tempfile.TemporaryDirectory() as tmp:
        path = sorted_copy(filename, Path(tmp) / 'sorted.osm.pbf')
        handler.apply_file(str(path), locations=True)
