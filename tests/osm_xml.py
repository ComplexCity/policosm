"""Tiny OSM XML writer used by the parsing tests (imported by the conftest files of each test folder)."""

from xml.sax.saxutils import quoteattr


def _tags(tags):
    return ''.join(f'<tag k={quoteattr(str(k))} v={quoteattr(str(v))}/>' for k, v in (tags or {}).items())


def osm_xml(nodes=None, ways=None, relations=None):
    """
    Build an OSM XML document.

    nodes: {id: (lon, lat)} or {id: (lon, lat, tags)}
    ways: [(id, [node refs], tags)]
    relations: [(id, [(type, ref, role)], tags)]
    Objects are written in the given order (lets tests create unsorted files).
    """
    parts = ["<?xml version='1.0' encoding='UTF-8'?>", "<osm version='0.6' generator='policosm-tests'>"]
    for nid, value in (nodes or {}).items():
        lon, lat = value[0], value[1]
        tags = value[2] if len(value) > 2 else None
        parts.append(f"<node id='{nid}' version='1' lat='{lat}' lon='{lon}'>{_tags(tags)}</node>")
    for wid, refs, tags in ways or []:
        nds = ''.join(f"<nd ref='{r}'/>" for r in refs)
        parts.append(f"<way id='{wid}' version='1'>{nds}{_tags(tags)}</way>")
    for rid, members, tags in relations or []:
        mem = ''.join(f"<member type='{t}' ref='{r}' role='{role}'/>" for t, r, role in members)
        parts.append(f"<relation id='{rid}' version='1'>{mem}{_tags(tags)}</relation>")
    parts.append('</osm>')
    return '\n'.join(parts)


def write_osm(path, **kwargs):
    path.write_text(osm_xml(**kwargs), encoding='utf-8')
    return path
