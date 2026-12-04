# Installation

policosm needs Python 3.10 or newer.

```bash
pip install policosm
```

Optional extras:

| extra | adds | for |
|---|---|---|
| `kde` | scikit-learn | kernel density estimation |
| `parquet` | pyarrow | GeoParquet files, the SIRENE parquet file |
| `plot` | matplotlib | maps in the tutorials |
| `elevation` | rasterio | elevation rasters (IGN RGE ALTI, Copernicus) |
| `all` | all of the above | |

```bash
pip install "policosm[all]"
```

## graph-tool (optional)

[graph-tool](https://graph-tool.skewed.de/) is used automatically when it is importable (`backend="auto"`): it is
much faster for whole-graph centralities (betweenness, closeness). Bounded searches (isochrones, facility counts)
are as fast or faster with scipy, and results are identical. graph-tool is not on PyPI; install it with conda-forge:

```bash
micromamba create -n policosm-gt -c conda-forge python=3.11 graph-tool geopandas osmium-tool pyosmium scipy
micromamba run -n policosm-gt pip install policosm
```

The repository contains `environment-graph-tool.yml` with the same environment.

## Data

policosm reads OpenStreetMap extracts in `.osm` or `.osm.pbf` format, for instance from
[Geofabrik](https://download.geofabrik.de/) or [BBBike](https://extract.bbbike.org/). The French SIRENE register
is on [data.gouv.fr](https://www.data.gouv.fr/datasets/base-sirene-des-entreprises-et-de-leurs-etablissements-siren-siret).

## Development

```bash
git clone https://github.com/ComplexCity/policosm.git
cd policosm
pip install -e ".[dev,docs]"
python -m pytest
mkdocs serve          # documentation at http://127.0.0.1:8000
```
