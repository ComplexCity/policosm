import pytest

from policosm.classes.boundaries import Boundaries

BOUNDARIES_OSM = """<?xml version='1.0' encoding='UTF-8'?>
<osm version='0.6'>
  <node id='1' lat='48.00' lon='2.00'/>
  <node id='2' lat='48.00' lon='2.01'/>
  <node id='3' lat='48.01' lon='2.01'/>
  <node id='4' lat='48.01' lon='2.00'/>
  <node id='5' lat='48.00' lon='2.02'/>
  <node id='6' lat='48.01' lon='2.02'/>
  <node id='7' lat='48.00' lon='2.03'/>
  <node id='8' lat='48.01' lon='2.03'/>
  <node id='9' lat='48.02' lon='2.03'/>
  <node id='10' lat='48.03' lon='2.04'/>
  <way id='100'>
    <nd ref='1'/><nd ref='2'/><nd ref='3'/><nd ref='4'/><nd ref='1'/>
    <tag k='boundary' v='administrative'/><tag k='admin_level' v='8'/><tag k='name' v='Alpha'/>
    <tag k='ref:INSEE' v='2A004'/><tag k='population' v='1 234'/>
  </way>
  <way id='101'><nd ref='2'/><nd ref='5'/><nd ref='6'/></way>
  <way id='102'><nd ref='6'/><nd ref='3'/><nd ref='2'/></way>
  <relation id='200'>
    <member type='way' ref='101' role='outer'/>
    <member type='way' ref='102' role='outer'/>
    <tag k='type' v='boundary'/><tag k='boundary' v='administrative'/><tag k='admin_level' v='8'/>
    <tag k='name' v='Beta'/><tag k='ref' v='B'/>
  </relation>
  <way id='103'>
    <nd ref='5'/><nd ref='7'/><nd ref='8'/><nd ref='6'/><nd ref='5'/>
    <tag k='boundary' v='administrative'/><tag k='admin_level' v='6'/><tag k='name' v='Region'/>
  </way>
  <way id='104'>
    <nd ref='7'/><nd ref='9'/><nd ref='8'/><nd ref='7'/>
    <tag k='boundary' v='administrative'/><tag k='admin_level' v='unknown'/>
  </way>
  <way id='105'>
    <nd ref='8'/><nd ref='9'/><nd ref='10'/><nd ref='8'/>
    <tag k='landuse' v='forest'/><tag k='admin_level' v='8'/>
  </way>
</osm>
"""


@pytest.fixture
def boundaries_file(tmp_path):
    path = tmp_path / "boundaries.osm"
    path.write_text(BOUNDARIES_OSM)
    return path


def read(path, **kwargs):
    handler = Boundaries(**kwargs)
    handler.apply_file(str(path), locations=True)
    return handler


def test_municipalities(boundaries_file):
    gdf = read(boundaries_file).to_geodataframe()
    assert gdf.crs.to_epsg() == 4326
    assert sorted(gdf.name) == ["Alpha", "Beta"]
    alpha = gdf.set_index("name").loc["Alpha"]
    assert alpha.osm_id == 100 and alpha.osm_type == "way"
    assert alpha.admin_level == 8 and alpha.insee == "2A004" and alpha.population == 1234
    assert alpha.geometry.geom_type == "MultiPolygon"
    beta = gdf.set_index("name").loc["Beta"]
    assert beta.osm_id == 200 and beta.osm_type == "relation" and beta.ref == "B"
    assert beta.population is None or beta.population != beta.population  # None / NaN
    assert beta.geometry.is_valid and beta.geometry.area > 0


def test_all_levels_and_projection(boundaries_file):
    gdf = read(boundaries_file, admin_levels=None).to_geodataframe(epsg=2154)
    assert sorted(gdf.name) == ["Alpha", "Beta", "Region"]  # invalid admin_level ignored
    assert gdf.crs.to_epsg() == 2154
    alpha = gdf.set_index("name").loc["Alpha"].geometry
    # about 744 m x 1112 m
    assert alpha.area == pytest.approx(744.0 * 1112.0, rel=0.02)


def test_level_filter(boundaries_file):
    gdf = read(boundaries_file, admin_levels=[6]).to_geodataframe()
    assert gdf.name.tolist() == ["Region"]


def test_empty_result_has_columns(tmp_path):
    path = tmp_path / "empty.osm"
    path.write_text("<?xml version='1.0' encoding='UTF-8'?><osm version='0.6'></osm>")
    gdf = read(path).to_geodataframe()
    assert gdf.empty
    assert list(gdf.columns) == ["osm_id", "osm_type", "name", "admin_level", "ref", "insee", "population",
                                 "geometry"]


def test_broken_geometry_is_skipped(boundaries_file):
    handler = Boundaries()

    class FakeTags(dict):
        pass

    class FakeArea:
        tags = FakeTags({"boundary": "administrative", "admin_level": "8"})

        def orig_id(self):
            return 1

    class BrokenFactory:
        def create_multipolygon(self, area):
            raise RuntimeError("invalid area")

    handler._wkb = BrokenFactory()
    handler.area(FakeArea())
    assert handler.records == []
