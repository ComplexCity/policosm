"""
Elevation of points anywhere in the world, from the most precise source available.

Providers return the ground elevation (metres) of points given in their own CRS, ``nan`` where they have no
data. :class:`ChainProvider` asks providers in order and keeps the first value found, which gives the source
hierarchy used by :func:`default_provider`:

1. France: IGN Géoplateforme altimetry service, LiDAR HD terrain model (50 cm) then RGE ALTI (1-5 m);
2. everywhere else (and gaps): Copernicus GLO-30 (30 m) cloud-optimised GeoTIFFs on AWS.

Copernicus is a *surface* model (DSM): in dense cities, building and tree heights leak into street elevations.
Use a bare-earth model when you have one (a national lidar DTM, GEDTM30, FABDEM for non-commercial work) with
:class:`RasterProvider`, and put it first in a :class:`ChainProvider`.

Network services are never called at import time; every provider takes a ``user_agent`` that identifies
the software only.
"""

from __future__ import annotations

import http.client
import json
import logging
import math
import time
import urllib.error
import urllib.request
from typing import Callable, Iterable, Sequence

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import CRS, Transformer

logger = logging.getLogger(__name__)

USER_AGENT = "policosm"
IGN_ALTI_URL = "https://data.geopf.fr/altimetrie/1.0/calcul/alti/rest/elevation.json"
IGN_RESOURCES = ("ign_lidar_hd_mnt_mono_wld", "ign_rge_alti_wld")
IGN_NODATA = -99999.0
# metropolitan France, Corsica included (the service also covers overseas territories with its own resources)
FRANCE_BOUNDS = (-5.3, 41.2, 9.7, 51.2)
COPERNICUS_URLS = {
    30: "https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_{tile}_DEM/Copernicus_DSM_COG_10_{tile}_DEM.tif",
    90: "https://copernicus-dem-90m.s3.amazonaws.com/Copernicus_DSM_COG_30_{tile}_DEM/Copernicus_DSM_COG_30_{tile}_DEM.tif",
}


class ElevationProvider:
    """Base class: ``sample(x, y)`` returns elevations (``nan`` where unknown) of points in ``self.crs``."""

    crs = CRS.from_epsg(4326)
    name = "provider"

    def sample(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:  # pragma: no cover - interface
        raise NotImplementedError

    def __repr__(self):
        return f"{type(self).__name__}({self.name!r})"


class FunctionProvider(ElevationProvider):
    """Elevation from a function ``f(x, y) -> z`` (synthetic terrains, tests, analytic surfaces)."""

    def __init__(self, function: Callable[[np.ndarray, np.ndarray], np.ndarray], crs=4326, name: str = "function"):
        self.function = function
        self.crs = CRS.from_user_input(crs)
        self.name = name

    def sample(self, x, y):
        return np.asarray(self.function(np.asarray(x, float), np.asarray(y, float)), dtype=float)


def _post_json(url: str, payload: dict, user_agent: str, timeout: float) -> dict:
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": user_agent})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


class IGNAltiProvider(ElevationProvider):
    """
    IGN Géoplateforme altimetry service (France and overseas territories).

    Parameters
    ----------
    resources : sequence of str
        Altimetry resources asked in order; points without data in one (``-99999``) are asked to the next.
        Default: LiDAR HD terrain model at 50 cm, then RGE ALTI.
    batch_size : int
        Points per request (the service accepts 5000).
    requests_per_second : float
        The service allows 5 requests per second.
    """

    name = "IGN"

    def __init__(self, resources: Sequence[str] = IGN_RESOURCES, batch_size: int = 5000,
                 requests_per_second: float = 4.0, user_agent: str = USER_AGENT, timeout: float = 60.0,
                 retries: int = 3, url: str = IGN_ALTI_URL):
        if not resources:
            raise ValueError("at least one resource is needed")
        if batch_size < 1 or requests_per_second <= 0:
            raise ValueError("batch_size and requests_per_second must be positive")
        self.resources = tuple(resources)
        self.batch_size = int(batch_size)
        self.interval = 1.0 / requests_per_second
        self.user_agent = user_agent
        self.timeout = timeout
        self.retries = retries
        self.url = url
        self._last = 0.0
        self.requests = 0

    def _request(self, payload: dict) -> dict:
        wait = self._last + self.interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        for attempt in range(self.retries + 1):
            try:
                self._last = time.monotonic()
                self.requests += 1
                return _post_json(self.url, payload, self.user_agent, self.timeout)
            except urllib.error.HTTPError as error:
                if error.code != 429 and error.code < 500:  # a bad request will not get better
                    detail = error.read()[:300].decode(errors="replace")
                    raise ValueError(f"IGN altimetry service: HTTP {error.code} {detail}") from error
                if attempt == self.retries:
                    raise
                logger.warning("IGN altimetry request failed (%s), retrying", error)
                time.sleep(2.0 * (attempt + 1))
            except (OSError, http.client.HTTPException, json.JSONDecodeError) as error:  # network, truncated
                if attempt == self.retries:
                    raise
                logger.warning("IGN altimetry request failed (%s), retrying", error)
                time.sleep(2.0 * (attempt + 1))

    def _query(self, lon: np.ndarray, lat: np.ndarray, resource: str) -> np.ndarray:
        out = np.full(len(lon), np.nan)
        for start in range(0, len(lon), self.batch_size):
            stop = start + self.batch_size
            payload = {"lon": "|".join(f"{v:.7f}" for v in lon[start:stop]),
                       "lat": "|".join(f"{v:.7f}" for v in lat[start:stop]),
                       "resource": resource, "zonly": "true", "delimiter": "|"}
            values = np.asarray(self._request(payload)["elevations"], dtype=float)
            if len(values) != len(lon[start:stop]):
                raise ValueError("the altimetry service returned a wrong number of elevations")
            values[values <= IGN_NODATA + 1] = np.nan
            out[start:stop] = values
        return out

    def sample(self, x, y):
        lon, lat = np.asarray(x, float), np.asarray(y, float)
        z = np.full(len(lon), np.nan)
        for resource in self.resources:
            missing = np.isnan(z)
            if not missing.any():
                break
            z[missing] = self._query(lon[missing], lat[missing], resource)
        return z


def _bilinear(array: np.ndarray, rows: np.ndarray, cols: np.ndarray, nodata=None) -> np.ndarray:
    """Bilinear interpolation of ``array`` at fractional pixel-centre coordinates (nan outside or on nodata)."""
    data = array.astype(float)
    if nodata is not None and not (isinstance(nodata, float) and math.isnan(nodata)):
        data[data == nodata] = np.nan
    h, w = data.shape
    r0, c0 = np.floor(rows).astype(int), np.floor(cols).astype(int)
    dr, dc = rows - r0, cols - c0
    # points on the last row/column interpolate with themselves
    r1, c1 = np.minimum(r0 + 1, h - 1), np.minimum(c0 + 1, w - 1)
    inside = (rows >= 0) & (cols >= 0) & (rows <= h - 1) & (cols <= w - 1)
    out = np.full(len(rows), np.nan)
    r0, c0, r1, c1, dr, dc = (a[inside] for a in (r0, c0, r1, c1, dr, dc))
    out[inside] = (data[r0, c0] * (1 - dr) * (1 - dc) + data[r0, c1] * (1 - dr) * dc
                   + data[r1, c0] * dr * (1 - dc) + data[r1, c1] * dr * dc)
    return out


class RasterProvider(ElevationProvider):
    """
    Any raster elevation model readable by rasterio: a local GeoTIFF, a VRT, or a cloud-optimised GeoTIFF URL
    (``https://...`` is read through GDAL's ``/vsicurl/``). Only the window around the points is read, and
    values are interpolated bilinearly.
    """

    def __init__(self, source: str, band: int = 1, name: str | None = None):
        self.source = str(source)
        self.band = band
        self.name = name or self.source
        self._crs = None

    @staticmethod
    def _rasterio():
        try:
            import rasterio
        except ImportError as error:  # pragma: no cover - depends on the environment
            raise ImportError("RasterProvider needs rasterio: pip install policosm[elevation]") from error
        return rasterio

    def _path(self):
        return f"/vsicurl/{self.source}" if self.source.startswith(("http://", "https://")) else self.source

    @property
    def crs(self):
        if self._crs is None:
            rasterio = self._rasterio()
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"), rasterio.open(self._path()) as src:
                self._crs = CRS.from_user_input(src.crs.to_wkt())
        return self._crs

    def sample(self, x, y):
        rasterio = self._rasterio()
        from rasterio.windows import Window

        x, y = np.asarray(x, float), np.asarray(y, float)
        out = np.full(len(x), np.nan)
        if not len(x):
            return out
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"), rasterio.open(self._path()) as src:
            if self._crs is None:
                self._crs = CRS.from_user_input(src.crs.to_wkt())
            inverse = ~src.transform
            cols, rows = inverse * (x, y)
            cols, rows = np.asarray(cols) - 0.5, np.asarray(rows) - 0.5  # pixel centres
            ok = np.isfinite(rows) & np.isfinite(cols)
            if not ok.any():
                return out
            r0 = max(int(np.floor(rows[ok].min())), 0)
            c0 = max(int(np.floor(cols[ok].min())), 0)
            r1 = min(int(np.floor(rows[ok].max())) + 2, src.height)
            c1 = min(int(np.floor(cols[ok].max())) + 2, src.width)
            if r1 <= r0 or c1 <= c0:
                return out
            array = src.read(self.band, window=Window(c0, r0, c1 - c0, r1 - r0))
            out[ok] = _bilinear(array, rows[ok] - r0, cols[ok] - c0, src.nodata)
        return out


def copernicus_tile(lon: float, lat: float) -> str:
    """Name of the 1° × 1° Copernicus DEM tile containing a point, e.g. ``N45_00_E004_00``."""
    la, lo = math.floor(lat), math.floor(lon)
    return f"{'N' if la >= 0 else 'S'}{abs(la):02d}_00_{'E' if lo >= 0 else 'W'}{abs(lo):03d}_00"


class CopernicusProvider(ElevationProvider):
    """
    Copernicus DEM GLO-30 (default) or GLO-90 from the public AWS bucket, worldwide.

    A digital *surface* model: expect a positive bias in built-up and forested areas. Missing tiles (open sea)
    give ``nan``.
    """

    name = "Copernicus"

    def __init__(self, resolution: int = 30, url_template: str | None = None):
        if resolution not in COPERNICUS_URLS and url_template is None:
            raise ValueError("resolution must be 30 or 90")
        self.resolution = resolution
        self.url_template = url_template or COPERNICUS_URLS[resolution]
        self.name = f"Copernicus GLO-{resolution}"
        self._missing: set[str] = set()

    def sample(self, x, y):
        lon, lat = np.asarray(x, float), np.asarray(y, float)
        out = np.full(len(lon), np.nan)
        tiles = np.array([copernicus_tile(a, b) for a, b in zip(lon, lat)], dtype=object)
        for tile in pd.unique(tiles):
            if tile in self._missing:
                continue
            mask = tiles == tile
            provider = RasterProvider(self.url_template.format(tile=tile), name=tile)
            try:
                out[mask] = provider.sample(lon[mask], lat[mask])
            except Exception as error:  # rasterio raises RasterioIOError for absent tiles
                if "rasterio" not in type(error).__module__:
                    raise
                logger.info("no Copernicus tile %s (%s)", tile, error)
                self._missing.add(tile)
        return out


class ChainProvider(ElevationProvider):
    """Ask several providers in order; each point keeps the first elevation found. ``sources`` records which."""

    name = "chain"

    def __init__(self, providers: Iterable[ElevationProvider]):
        self.providers = list(providers)
        if not self.providers:
            raise ValueError("ChainProvider needs at least one provider")
        self.last_sources = None

    def sample_with_sources(self, x, y, crs=4326) -> tuple[np.ndarray, np.ndarray]:
        x, y = np.asarray(x, float), np.asarray(y, float)
        z = np.full(len(x), np.nan)
        sources = np.full(len(x), None, dtype=object)
        for provider in self.providers:
            missing = np.isnan(z)
            if not missing.any():
                break
            px, py = _transform(x[missing], y[missing], crs, provider.crs)
            found = provider.sample(px, py)
            z[missing] = found
            sources[np.flatnonzero(missing)[~np.isnan(found)]] = provider.name
        return z, sources

    def sample(self, x, y):
        z, self.last_sources = self.sample_with_sources(x, y, self.crs)
        return z


def _transform(x, y, source, target):
    source, target = CRS.from_user_input(source), CRS.from_user_input(target)
    if source == target:
        return np.asarray(x, float), np.asarray(y, float)
    transformer = Transformer.from_crs(source, target, always_xy=True)
    tx, ty = transformer.transform(np.asarray(x, float), np.asarray(y, float))
    return np.asarray(tx, float), np.asarray(ty, float)


def _intersects(bounds, other) -> bool:
    return not (bounds[2] < other[0] or bounds[0] > other[2] or bounds[3] < other[1] or bounds[1] > other[3])


def default_provider(bounds: Sequence[float] | None = None, user_agent: str = USER_AGENT) -> ChainProvider:
    """
    The most precise providers for an area given as ``(west, south, east, north)`` in degrees: IGN then
    Copernicus GLO-30 in France, Copernicus GLO-30 elsewhere (or everywhere when *bounds* is None).
    """
    providers = []
    if bounds is not None and _intersects(bounds, FRANCE_BOUNDS):
        providers.append(IGNAltiProvider(user_agent=user_agent))
    providers.append(CopernicusProvider(30))
    return ChainProvider(providers)


def _xy(points, crs):
    if isinstance(points, (gpd.GeoSeries, gpd.GeoDataFrame)):
        if points.crs is None:
            raise ValueError("points need a CRS")
        geometry = points.geometry if isinstance(points, gpd.GeoDataFrame) else points
        if not (geometry.geom_type == "Point").all():
            geometry = geometry.representative_point()
        return geometry.x.to_numpy(), geometry.y.to_numpy(), points.crs, points.index
    array = np.asarray(points, float).reshape(-1, 2)
    return array[:, 0], array[:, 1], CRS.from_user_input(crs), pd.RangeIndex(len(array))


def elevation_at(points, provider: ElevationProvider | str = "auto", crs=4326, decimals: int | None = 2,
                 return_source: bool = False):
    """
    Ground elevation (m) of points.

    Parameters
    ----------
    points : GeoSeries, GeoDataFrame or array of (x, y)
        Non-point geometries use their representative point. Arrays are in *crs* (default lon/lat).
    provider : ElevationProvider or "auto"
        ``"auto"`` picks :func:`default_provider` for the area of the points.
    decimals : int, optional
        Coordinates are rounded to this many decimals of a metre so that each location is queried once
        (geographic coordinates get 5 more decimals: 1e-5 degree is about 1 m). None queries every point.
    return_source : bool
        Also return the name of the provider that answered each point (ChainProvider only).

    Returns
    -------
    pandas.Series (and a Series of sources)
    """
    x, y, crs, index = _xy(points, crs)
    if provider == "auto":
        lon, lat = _transform(x, y, crs, 4326)
        bounds = (np.nanmin(lon), np.nanmin(lat), np.nanmax(lon), np.nanmax(lat)) if len(lon) else None
        provider = default_provider(bounds)
    if not isinstance(provider, ElevationProvider):
        raise TypeError("provider must be an ElevationProvider or 'auto'")
    if decimals is not None and len(x):
        digits = decimals + 5 if crs.is_geographic else decimals
        keys = np.column_stack([np.round(x, digits), np.round(y, digits)])
        unique, inverse = np.unique(keys, axis=0, return_inverse=True)
        inverse = inverse.ravel()
        ux, uy = unique[:, 0], unique[:, 1]
    else:
        ux, uy, inverse = x, y, np.arange(len(x))
    if isinstance(provider, ChainProvider):
        z, sources = provider.sample_with_sources(ux, uy, crs)
    else:
        px, py = _transform(ux, uy, crs, provider.crs)
        z = provider.sample(px, py)
        sources = np.where(np.isnan(z), None, provider.name).astype(object)
    elevation = pd.Series(z[inverse] if len(x) else z, index=index, name="elevation", dtype=float)
    if return_source:
        return elevation, pd.Series(sources[inverse] if len(x) else sources, index=index, name="source",
                                    dtype=object)
    return elevation
