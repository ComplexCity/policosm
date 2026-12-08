"""
policosm
========

Extract, explore, analyse and draw OpenStreetMap based city extracts.
Roads, buildings, green spaces and public transport become GeoDataFrames and
networks ready for urban network analysis.

    >>> import policosm as pco
    >>> edges, nodes = pco.extractors.roads_network("city.osm.pbf")

Sub-packages are imported lazily, so ``import policosm`` stays fast.

Created in June 2016 in ComplexCity Lab, @author: github.com/fpfaende
"""

import importlib

__version__ = "0.2.0"

_SUBPACKAGES = ("classes", "data", "extractors", "functions", "geoFunctions", "geoNetworks", "readwrite", "utils")

__all__ = list(_SUBPACKAGES) + ["__version__"]


def __getattr__(name):
    if name in _SUBPACKAGES:
        module = importlib.import_module(f"{__name__}.{name}")
        globals()[name] = module
        return module
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_SUBPACKAGES))
