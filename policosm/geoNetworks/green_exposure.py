"""
Green exposure: how much green people meet along streets, and how far they are from the nearest green.

Two people-centred measures of green infrastructure (Pfaender, Valsecchi, Sun and Chen, 2022, *Green Exposure as a
People-Centered Metric for Green Infrastructures: A Shanghai Case Study*, in Cheshmehzangi (ed.), *Green
Infrastructure in Chinese Cities*, Springer, doi:10.1007/978-981-16-9174-4_10):

``street_green_ratio``
    Share of green inside a band on each side of a street. The street is widened to its carriageway
    (``width``, from lanes and national lane widths), then buffered by *buffer* metres (15 m in the chapter: the
    sidewalk and what is seen beside it, stopping at the buildings); the ratio is the green area in the band
    divided by the band area minus the carriageway.

``distance_to_green``
    Typical distance to the nearest green space. Space is split into Voronoi regions around green spaces;
    regions and green spaces are approximated as circles, and the distance is the region radius minus the green
    radius. Averaged per zone when zones are given.

Both take green spaces as returned by :func:`policosm.extractors.green_spaces.green_spaces`, in a metric CRS.
Points (single trees, plants) and lines (hedges, tree rows) are turned into small polygons first.
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

__all__ = ["green_polygons", "street_green_ratio", "distance_to_green"]


def green_polygons(green: gpd.GeoDataFrame, point_radius: float = 3.0, line_width: float = 2.0,
                   dissolve: bool = True) -> gpd.GeoSeries:
    """
    Green spaces as polygons.

    Parameters
    ----------
    green : GeoDataFrame
        Green spaces (polygons, lines, points) in a metric CRS.
    point_radius : float
        Radius in metres given to point features (a tree crown). When a ``diameter_crown`` column is present and
        filled, half of it is used instead.
    line_width : float
        Width in metres given to line features (hedges, tree rows). 0 drops lines.
    dissolve : bool
        Merge overlapping features (trees inside parks...) into disjoint polygons, so that areas are not counted
        twice.

    Returns
    -------
    GeoSeries
        Polygons, in the CRS of *green*.
    """
    if green.crs is not None and green.crs.is_geographic:
        raise ValueError("green spaces must be in a metric CRS (pass epsg= or project_to_meters=True)")
    geoms = green.geometry.values
    kinds = shapely.get_type_id(geoms)
    out = np.array(geoms, dtype=object)
    points = (kinds == 0) | (kinds == 4)
    lines_ = (kinds == 1) | (kinds == 2) | (kinds == 5)
    if points.any():
        radius = np.full(len(green), float(point_radius))
        if "diameter_crown" in green.columns:
            crown = pd.to_numeric(green["diameter_crown"], errors="coerce").to_numpy(dtype=float) / 2
            radius = np.where(np.isfinite(crown) & (crown > 0), crown, radius)
        out[points] = shapely.buffer(geoms[points], radius[points]) if point_radius > 0 else None
    if lines_.any():
        out[lines_] = shapely.buffer(geoms[lines_], line_width / 2, cap_style="flat") if line_width > 0 else None
    out = gpd.GeoSeries(out, crs=green.crs)
    out = out[out.notna() & ~out.is_empty]
    if dissolve and len(out):
        merged = shapely.union_all(out.values)
        out = gpd.GeoSeries(shapely.get_parts(merged), crs=green.crs)
    return out.reset_index(drop=True)


def street_green_ratio(edges: gpd.GeoDataFrame, green: gpd.GeoDataFrame, buffer: float = 15.0,
                       width_column: str | None = "width", default_width: float = 3.0, point_radius: float = 3.0,
                       line_width: float = 2.0) -> pd.Series:
    """
    Share of green in a band of *buffer* metres on each side of every street.

    Parameters
    ----------
    edges : GeoDataFrame
        Street edges in a metric CRS (a policosm road network has a ``width`` column).
    green : GeoDataFrame
        Green spaces in the same CRS, from :func:`policosm.extractors.green_spaces.green_spaces`.
    buffer : float
        Band width in metres beyond the carriageway; 15 m keeps the sidewalk and what is seen from it.
    width_column : str or None
        Column with the carriageway width in metres. None: every street has *default_width*.
    default_width : float
        Width of streets with no width.
    point_radius, line_width : float
        Size given to point and line green features, see :func:`green_polygons`.

    Returns
    -------
    Series
        Green ratio between 0 and 1, indexed like *edges*. Streets whose band is empty get NaN.

    Examples
    --------
    >>> edges["green_ratio"] = street_green_ratio(edges, green)         # doctest: +SKIP
    >>> edges.groupby("level").green_ratio.median()                     # doctest: +SKIP
    """
    if edges.crs is not None and green.crs is not None and edges.crs != green.crs:
        raise ValueError("edges and green spaces must share the same CRS")
    if edges.crs is not None and edges.crs.is_geographic:
        raise ValueError("edges must be in a metric CRS")
    if width_column is not None and width_column in edges.columns:
        width = pd.to_numeric(edges[width_column], errors="coerce").to_numpy(dtype=float)
        width = np.where(np.isfinite(width) & (width > 0), width, default_width)
    else:
        width = np.full(len(edges), float(default_width))
    lines_ = edges.geometry.values
    street = shapely.buffer(lines_, width / 2, cap_style="flat")
    band = shapely.difference(shapely.buffer(lines_, width / 2 + buffer, cap_style="flat"), street)
    band_area = shapely.area(band)
    ratio = np.full(len(edges), np.nan)
    ratio[band_area > 0] = 0.0

    parts = green_polygons(green, point_radius=point_radius, line_width=line_width).values
    if len(parts):
        tree = shapely.STRtree(parts)
        band_idx, part_idx = tree.query(band, predicate="intersects")
        if len(band_idx):
            areas = shapely.area(shapely.intersection(band[band_idx], parts[part_idx]))
            green_area = np.bincount(band_idx, weights=areas, minlength=len(edges))
            ok = band_area > 0
            ratio[ok] = np.clip(green_area[ok] / band_area[ok], 0.0, 1.0)
    return pd.Series(ratio, index=edges.index, name="green_ratio")


def distance_to_green(green: gpd.GeoDataFrame, extent=None, zones: gpd.GeoDataFrame | None = None,
                      min_area: float = 0.0, point_radius: float = 3.0, line_width: float = 2.0):
    """
    Typical distance to the nearest green space, from Voronoi regions approximated as circles.

    Every green polygon gets the Voronoi region of its centroid, clipped to *extent*. With :math:`A_r` the region
    area and :math:`A_g` the green area, the distance is :math:`\\sqrt{A_r/\\pi} - \\sqrt{A_g/\\pi}` (at least 0):
    how far one walks, on average, from the edge of the region to the edge of the green.

    Parameters
    ----------
    green : GeoDataFrame
        Green spaces in a metric CRS.
    extent : shapely geometry, optional
        Area of study. Default: the convex hull of the green spaces.
    zones : GeoDataFrame, optional
        Zones (communes, IRIS, neighbourhoods) to average the distance in, weighted by the area of each region
        inside the zone.
    min_area : float
        Ignore green polygons smaller than this many square metres (keep only parks of at least 2 ha with 20000).
    point_radius, line_width : float
        Size given to point and line green features, see :func:`green_polygons`.

    Returns
    -------
    GeoDataFrame or Series
        Without *zones*: the Voronoi regions with ``green_area``, ``region_area`` and ``green_distance`` (metres).
        With *zones*: a ``distance_to_green`` Series indexed like *zones*.
    """
    parts = green_polygons(green, point_radius=point_radius, line_width=line_width)
    parts = parts[parts.area >= min_area].reset_index(drop=True)
    if len(parts) == 0:
        raise ValueError("no green polygon left")
    if extent is None:
        extent = shapely.convex_hull(shapely.union_all(parts.values))
    seeds = shapely.multipoints(shapely.centroid(parts.values))
    cells = shapely.get_parts(shapely.voronoi_polygons(seeds, extend_to=extent))
    cells = shapely.intersection(cells, extent)
    # match every cell back to the green polygon whose centroid it contains
    tree = shapely.STRtree(cells)
    owner, cell = tree.query(shapely.centroid(parts.values), predicate="intersects")
    region = np.empty(len(parts), dtype=object)
    order = np.argsort(owner, kind="stable")
    owner, cell = owner[order], cell[order]
    first = np.unique(owner, return_index=True)[1]
    region[owner[first]] = cells[cell[first]]
    missing = np.array([r is None for r in region])
    region[missing] = shapely.intersection(parts.values[missing], extent)  # duplicated centroids
    regions = gpd.GeoDataFrame({"green_area": parts.area.to_numpy()}, geometry=list(region), crs=parts.crs)
    regions["region_area"] = regions.area
    regions["green_distance"] = np.clip(np.sqrt(regions.region_area / np.pi) - np.sqrt(regions.green_area / np.pi),
                                  0.0, None)
    if zones is None:
        return regions
    zones = zones.to_crs(regions.crs) if zones.crs != regions.crs else zones
    z = gpd.GeoDataFrame({"zone": np.arange(len(zones))}, geometry=zones.geometry.values, crs=zones.crs)
    pieces = gpd.overlay(regions[["green_distance", "geometry"]], z, how="intersection", keep_geom_type=True)
    pieces["w"] = pieces.area
    pieces["wd"] = pieces["w"] * pieces["green_distance"]
    sums = pieces.groupby("zone")[["wd", "w"]].sum()
    out = pd.Series(np.nan, index=np.arange(len(zones)))
    out.loc[sums.index] = (sums.wd / sums.w).to_numpy()
    out.index = zones.index
    return out.rename("distance_to_green")
