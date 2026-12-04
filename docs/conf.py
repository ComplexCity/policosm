"""Sphinx configuration of the policosm documentation."""

import json
import shutil
import sys
from pathlib import Path

DOCS = Path(__file__).resolve().parent
ROOT = DOCS.parent
sys.path.insert(0, str(ROOT))

project = "policosm"
author = "Fabien Pfaender"
copyright = "2014-2026, Fabien Pfaender, ComplexCity"
try:
    from importlib.metadata import version as _version
    release = _version("policosm")
except Exception:  # not installed: read pyproject
    release = "0.2"
version = ".".join(release.split(".")[:2])

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.napoleon",
    "sphinx.ext.intersphinx",
    "sphinx.ext.viewcode",
    "myst_nb",
    "sphinx_design",
    "sphinx_copybutton",
]
source_suffix = {".rst": "restructuredtext", ".md": "myst-nb", ".ipynb": "myst-nb"}
exclude_patterns = ["_build", "**.ipynb_checkpoints", "conf.py", "* 2.*", "**/* 2.*"]  # "* 2" files: sync conflict copies

# notebooks are executed in the repository (they need the Lyon extract); the site shows the saved outputs
nb_execution_mode = "off"
myst_enable_extensions = ["colon_fence", "deflist", "dollarmath", "attrs_inline"]
myst_heading_anchors = 3

autodoc_member_order = "bysource"
autodoc_typehints = "none"
autodoc_default_options = {"members": True, "show-inheritance": False}
napoleon_numpy_docstring = True
napoleon_google_docstring = False
napoleon_use_rtype = False

intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
    "geopandas": ("https://geopandas.org/en/stable/", None),
    "networkx": ("https://networkx.org/documentation/stable/", None),
    "shapely": ("https://shapely.readthedocs.io/en/stable/", None),
}

html_theme = "pydata_sphinx_theme"
html_title = "policosm"
html_static_path = ["_static"]
html_css_files = ["policosm.css"]
html_show_sourcelink = False
html_theme_options = {
    "github_url": "https://github.com/ComplexCity/policosm",
    "navbar_align": "left",
    "header_links_before_dropdown": 7,
    "show_toc_level": 2,
    "navigation_with_keys": False,
    "secondary_sidebar_items": ["page-toc"],
    "footer_start": ["copyright"],
    "footer_end": ["sphinx-version"],
    "pygments_light_style": "default",
    "pygments_dark_style": "github-dark",
}
html_context = {"default_mode": "light"}
html_sidebars = {"index": [], "gallery": [], "case-studies": [], "osmnx": [], "getting-started": []}

# tutorials: the notebooks live in examples/notebooks; copy the published ones next to the docs
TUTORIALS = [
    "extract-osm-layers", "graphs-and-locations", "sirene-and-osm-facilities",
    "network-cleaning", "network-analysis", "multilayer-network",
    "travel-times-and-isochrones", "safe-cycling", "isochrone-coverage", "green-exposure",
    "gps-speed-and-slope", "energy-model", "spatial-tools-and-io",
]


def _copy_tutorials():
    target = DOCS / "tutorials"
    target.mkdir(exist_ok=True)
    for name in TUTORIALS:
        source = ROOT / "examples" / "notebooks" / f"{name}.ipynb"
        if source.exists():
            shutil.copy2(source, target / source.name)
        else:
            print(f"WARNING: tutorial notebook not found: {source}")


def _write_gallery():
    """docs/gallery.md from the figures of tools/make_gallery.py (docs/_static/gallery/index.json)."""
    index = DOCS / "_static" / "gallery" / "index.json"
    figures = json.loads(index.read_text()) if index.exists() else []
    groups: dict[str, list] = {}
    for figure in figures:
        module = figure["function"].split(".")[1] if figure["function"].count(".") >= 2 else "policosm"
        groups.setdefault(module, []).append(figure)
    titles = {"extractors": "Extracting OpenStreetMap layers", "classes": "OSM handlers",
              "geoNetworks": "Street networks", "geoFunctions": "Geometry", "functions": "Spatial statistics",
              "readwrite": "Input and output", "utils": "Utilities"}
    lines = ["# Gallery", "",
             "What each main function does, in one picture. Every figure is drawn by "
             "[`tools/make_gallery.py`](https://github.com/ComplexCity/policosm/blob/master/tools/make_gallery.py) "
             "from the function itself on a small synthetic example; the name under each figure links to its reference.", ""]
    for module in ["extractors", "classes", "geoNetworks", "geoFunctions", "functions", "readwrite", "utils"]:
        if module not in groups:
            continue
        lines += [f"## {titles[module]}", "", "::::{grid} 2 3 4 4", ":gutter: 3", ""]
        for figure in groups.pop(module):
            lines += [f":::{{grid-item-card}} {figure['title']}",
                      f":img-top: _static/gallery/{figure['file']}",
                      ":class-card: gallery-card", "",
                      figure["caption"], "",
                      f"{{py:obj}}`~{figure['function']}`",
                      ":::", ""]
        lines += ["::::", ""]
    (DOCS / "gallery.md").write_text("\n".join(lines))


def setup(app):
    _copy_tutorials()
    _write_gallery()
