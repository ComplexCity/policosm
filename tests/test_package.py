import pytest

import policosm


def test_lazy_subpackages():
    assert policosm.__version__ == "0.2.0"
    assert "geoNetworks" in dir(policosm)
    assert policosm.geoNetworks.IsochroneCalculator is not None
    assert policosm.extractors.roads_network is not None
    with pytest.raises(AttributeError):
        policosm.not_a_module


@pytest.mark.integration
def test_end_to_end_pipeline(data_dir, tmp_path):
    """OSM file -> roads -> clean -> analysis -> isochrone -> io, on a real extract."""
    from shapely.geometry import Point

    from policosm.extractors import roads_network
    from policosm.geoNetworks import centrality, clean, isochrone, metrics
    from policosm.readwrite import read_network, write_network

    edges, nodes = roads_network(str(data_dir / "miribel-extract.osm"), country_iso3="fra", simplify=True)
    assert len(edges) > 0 and edges.crs.is_projected and "path" in edges.columns
    edges = clean.clean_network(edges, keep_largest_component=True)
    stats = metrics.basic_stats(edges)
    assert stats["n"] > 0 and stats["street_length_total"] > 0
    mca = centrality.multiple_centrality_assessment(edges)
    assert len(mca) == stats["n"]
    origin = Point(edges.geometry.iloc[0].coords[0])
    poly = isochrone.IsochroneCalculator(edges, mode="foot", directed=False).compute(origin, 300)
    assert poly.area > 0
    written = write_network(edges, tmp_path / "miribel.gpkg", nodes)
    edges2, nodes2 = read_network(written[0])
    assert len(edges2) == len(edges) and isinstance(edges2["path"].iloc[0], list)
