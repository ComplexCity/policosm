import importlib.util
from pathlib import Path

import geopandas as gpd
import networkx as nx
import pytest

from policosm.__main__ import build_parser, main, write_network

_spec = importlib.util.spec_from_file_location('cli_osm_xml', Path(__file__).with_name('osm_xml.py'))
_osm_xml = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_osm_xml)

NODES = {1: (2.350, 48.850), 2: (2.351, 48.850), 3: (2.352, 48.850)}


@pytest.fixture
def extract(tmp_path):
    return _osm_xml.write_osm(tmp_path / 'city.osm', nodes=NODES,
                              ways=[(100, [1, 2, 3], {'highway': 'residential', 'oneway': 'yes'})])


def test_parser_defaults():
    args = build_parser().parse_args(['in.osm'])
    assert args.output == 'roads.gpkg' and not args.directed and args.country == 'zzz' and args.levels == (2, 8)


def test_gpkg(tmp_path, extract):
    out = tmp_path / 'roads.gpkg'
    assert main([str(extract), '-o', str(out), '--directed', '-c', 'fra', '-v']) == 0
    edges = gpd.read_file(out, layer='edges')
    nodes = gpd.read_file(out, layer='nodes')
    assert sorted(edges.osm_id) == ['100-0', '100-0-f', '100-1', '100-1-f']
    assert len(nodes) == 3 and edges.crs.to_epsg() == 3949


def test_parquet_and_geojson(tmp_path, extract):
    pytest.importorskip('pyarrow')
    out = tmp_path / 'roads.parquet'
    assert main([str(extract), '-o', str(out), '--epsg', '2154']) == 0
    assert gpd.read_parquet(out).crs.to_epsg() == 2154
    assert len(gpd.read_parquet(tmp_path / 'roads_nodes.parquet')) == 3
    out = tmp_path / 'roads.geojson'
    assert main([str(extract), '-o', str(out), '--wgs84']) == 0
    assert len(gpd.read_file(out)) == 2
    assert (tmp_path / 'roads_nodes.geojson').exists()


def test_graphml_with_simplify(tmp_path, extract):
    pytest.importorskip('policosm.geoNetworks.simplify')
    out = tmp_path / 'roads.graphml'
    assert main([str(extract), '-o', str(out), '--simplify', '--levels', '3', '8']) == 0
    graph = nx.read_graphml(out)
    assert graph.number_of_edges() == 1
    data = next(iter(graph.edges(data=True)))[2]
    assert data['geometry'].startswith('LINESTRING') and data['path'] == '[1, 2, 3]'


def test_errors(tmp_path, extract, capsys):
    assert main([str(extract), '-o', str(tmp_path / 'roads.shp')]) == 2
    assert main([str(tmp_path / 'missing.osm'), '-o', str(tmp_path / 'roads.gpkg')]) == 2
    assert 'does not exist' in capsys.readouterr().err
    with pytest.raises(ValueError):
        write_network(gpd.GeoDataFrame(), gpd.GeoDataFrame(), tmp_path / 'x.csv')


def test_verbose_does_not_touch_root_logger(tmp_path, extract):
    import logging
    root_level = logging.getLogger().level
    main([str(extract), '-o', str(tmp_path / 'a.gpkg'), '-v'])
    main([str(extract), '-o', str(tmp_path / 'b.gpkg'), '-v'])
    assert logging.getLogger().level == root_level
    assert sum(getattr(h, '_policosm_cli', False) for h in logging.getLogger('policosm').handlers) == 1
