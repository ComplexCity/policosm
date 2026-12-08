from policosm.extractors.transportation import admin_boundaries, transit_network

OSM = """<?xml version='1.0' encoding='UTF-8'?>
<osm version='0.6'>
  <node id='1' lat='48.85' lon='2.350'><tag k='name' v='A'/></node>
  <node id='2' lat='48.85' lon='2.355'/>
  <node id='3' lat='48.85' lon='2.360'><tag k='name' v='B'/></node>
  <node id='4' lat='48.86' lon='2.360'/>
  <node id='5' lat='48.86' lon='2.350'/>
  <way id='10'><nd ref='3'/><nd ref='2'/><nd ref='1'/></way>
  <way id='11'>
    <nd ref='1'/><nd ref='3'/><nd ref='4'/><nd ref='5'/><nd ref='1'/>
    <tag k='boundary' v='administrative'/><tag k='admin_level' v='8'/><tag k='name' v='Town'/>
  </way>
  <relation id='20'>
    <member type='node' ref='1' role='stop'/>
    <member type='node' ref='3' role='stop'/>
    <member type='way' ref='10' role=''/>
    <tag k='type' v='route'/><tag k='route' v='tram'/>
  </relation>
</osm>
"""


def test_transit_network(tmp_path):
    path = tmp_path / "city.osm"
    path.write_text(OSM)
    routes, stops, edges = transit_network(str(path), modes=("tram",), speeds={"tram": 36.0}, epsg=2154)
    assert routes.index.tolist() == [20]
    assert stops.stop_id.tolist() == [1, 3]
    assert list(zip(edges.u, edges.v)) == [(1, 3)]
    assert edges.travel_time.iloc[0] == edges.length.iloc[0] / 10.0
    routes, stops, edges = transit_network(str(path), project_to_meters=False)
    assert edges is None and routes.crs.to_epsg() == 4326


def test_admin_boundaries(tmp_path):
    path = tmp_path / "city.osm"
    path.write_text(OSM)
    gdf = admin_boundaries(path)
    assert gdf.name.tolist() == ["Town"]
    assert admin_boundaries(path, admin_levels=[4], epsg=2154).empty
