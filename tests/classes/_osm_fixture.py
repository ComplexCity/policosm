"""Local OSM-XML fixture for the parsing tests of tests/classes (kept out of conftest.py: folder shared with other suites)."""
import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('policosm_tests_osm_xml', Path(__file__).parents[1] / 'osm_xml.py')
_osm_xml = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_osm_xml)
osm_xml = _osm_xml.osm_xml


@pytest.fixture
def write_osm(tmp_path):
    def _write(name='extract.osm', **kwargs):
        return _osm_xml.write_osm(tmp_path / name, **kwargs)
    return _write
