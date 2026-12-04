"""
Kernel density estimation of point layers (buildings, nodes, stops...).

Replaces ``getKernelDensityEstimation`` and
``getKernelDensityEstimationForDifferentGrids``, which imported the removed
``sklearn.grid_search`` module and passed ``zip`` objects to ``fit``.

scikit-learn is an optional dependency (``pip install policosm[kde]``).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import shapely

__all__ = ["KDEResult", "kernel_density", "density_grid", "grid"]


def _require_sklearn():
    try:
        from sklearn.model_selection import GridSearchCV
        from sklearn.neighbors import KernelDensity
    except ImportError as error:  # pragma: no cover - sklearn is installed in dev
        raise ImportError("kernel density estimation needs scikit-learn: pip install policosm[kde]") from error
    return GridSearchCV, KernelDensity


def _coordinates(points) -> np.ndarray:
    if hasattr(points, "geometry"):
        geoms = points.geometry
        if not (geoms.geom_type == "Point").all():
            geoms = geoms.centroid
        return shapely.get_coordinates(geoms.to_numpy())
    xy = np.asarray(points, dtype=float)
    if xy.ndim != 2 or xy.shape[1] != 2:
        raise ValueError("points must be a GeoDataFrame/GeoSeries or an (n, 2) array")
    return xy


def grid(bbox, size: int = 100) -> tuple[np.ndarray, np.ndarray]:
    """``(x, y)`` mesh of ``size x size`` cells over ``bbox = (minx, miny, maxx, maxy)``."""
    minx, miny, maxx, maxy = bbox
    if size < 2:
        raise ValueError("size must be >= 2")
    if maxx <= minx or maxy <= miny:
        raise ValueError("bbox must have a positive extent")
    return np.mgrid[minx:maxx:complex(0, size), miny:maxy:complex(0, size)]


@dataclass
class KDEResult:
    """Fitted kernel and the density evaluated on a regular grid."""

    kernel: object
    bandwidth: float
    x: np.ndarray
    y: np.ndarray
    density: np.ndarray
    bbox: tuple

    def evaluate(self, xy) -> np.ndarray:
        """Density at the given ``(n, 2)`` coordinates."""
        return np.exp(self.kernel.score_samples(np.asarray(xy, dtype=float)))


def kernel_density(points, bandwidth: float | None = None, bbox=None, size: int = 100, weights=None,
                   kernel: str = "gaussian", metric: str = "euclidean", metric_params: dict | None = None,
                   bandwidths=None, cv: int = 5) -> KDEResult:
    """
    Fit a kernel density estimate and evaluate it on a grid.

    Parameters
    ----------
    points : GeoDataFrame, GeoSeries or (n, 2) array
        Locations in a projected CRS (bandwidth then is in metres).
    bandwidth : float, optional
        Kernel bandwidth.  When ``None`` it is chosen by cross-validated
        grid search over *bandwidths* (default: 20 values from 1/50 to 1/2
        of the larger extent).
    bbox : (minx, miny, maxx, maxy), optional
        Evaluation extent, defaults to the points' bounds.
    size : int
        Number of grid cells per axis.
    weights : array-like, optional
        Sample weights (e.g. building floor area).
    kernel, metric, metric_params :
        Passed to :class:`sklearn.neighbors.KernelDensity`.  A custom
        network metric can be given through ``metric="pyfunc"``.
    cv : int
        Cross-validation folds for the bandwidth search.
    """
    GridSearchCV, KernelDensity = _require_sklearn()
    xy = _coordinates(points)
    if len(xy) < 2:
        raise ValueError("at least two points are needed")
    if bbox is None:
        minx, miny, maxx, maxy = xy[:, 0].min(), xy[:, 1].min(), xy[:, 0].max(), xy[:, 1].max()
        # pad by 3 bandwidths (or 5 % of the extent) so the kernels' tails and collinear samples fit
        pad = 3.0 * bandwidth if bandwidth else 0.05 * max(maxx - minx, maxy - miny, 1.0)
        bbox = (minx - pad, miny - pad, maxx + pad, maxy + pad)
    bbox = tuple(float(v) for v in bbox)
    algorithm = "ball_tree" if metric != "euclidean" else "auto"
    options = dict(kernel=kernel, metric=metric, metric_params=metric_params, algorithm=algorithm)
    if bandwidth is None:
        extent = max(bbox[2] - bbox[0], bbox[3] - bbox[1]) or 1.0
        if bandwidths is None:
            bandwidths = np.linspace(extent / 50.0, extent / 2.0, 20)
        folds = max(2, min(cv, len(xy)))
        search = GridSearchCV(KernelDensity(**options), {"bandwidth": np.asarray(bandwidths, dtype=float)}, cv=folds)
        search.fit(xy, sample_weight=weights)
        bandwidth = float(search.best_params_["bandwidth"])
        estimator = search.best_estimator_
    else:
        if bandwidth <= 0:
            raise ValueError("bandwidth must be > 0")
        estimator = KernelDensity(bandwidth=bandwidth, **options).fit(xy, sample_weight=weights)
    x, y = grid(bbox, size)
    density = np.exp(estimator.score_samples(np.column_stack([x.ravel(), y.ravel()]))).reshape(x.shape)
    return KDEResult(kernel=estimator, bandwidth=float(bandwidth), x=x, y=y, density=density, bbox=bbox)


def density_grid(points, grid_sizes=(50, 100, 200), **kwargs) -> dict[int, KDEResult]:
    """
    Evaluate the same KDE on several grid resolutions (replacement of
    ``getKernelDensityEstimationForDifferentGrids``).  The kernel is fitted
    once (bandwidth search included) and re-evaluated for each size.
    """
    sizes = list(grid_sizes)
    if not sizes:
        raise ValueError("grid_sizes must not be empty")
    first = kernel_density(points, size=sizes[0], **kwargs)
    results = {sizes[0]: first}
    for size in sizes[1:]:
        x, y = grid(first.bbox, size)
        density = first.evaluate(np.column_stack([x.ravel(), y.ravel()])).reshape(x.shape)
        results[size] = KDEResult(first.kernel, first.bandwidth, x, y, density, first.bbox)
    return results
