"""Build a ground-elevation height grid from cached LIDAR tiles (FR-10).

Only LAS classification 2 ("ground") points count -- buildings, trees,
and noise returns are excluded. ADR-0005's rules-based-first philosophy
applies here too: this is a plain grid average, not an ML-fitted surface.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

import laspy
import numpy as np
import pyproj
import shapely
from shapely.geometry import Polygon

from quadwright.geo.footprints import campus_bbox_local, utm_crs_for_bbox

GROUND_CLASSIFICATION = 2


class HeightGrid:
    """A regular grid of ground elevations in local UTM meters.

    `heights_m[row, col]` is the mean ground elevation around the grid
    *point* at `origin_m + (col, row) * cell_size_m` -- the half cell on
    every side of it, not the cell that starts there. The terrain mesh
    puts a vertex on each of these points, so averaging one-sided cells
    would slide the whole landscape half a cell southwest of the buildings.

    `origin_m` is the grid's (min_x, min_y) corner, matching the same
    origin `quadwright.mesh.scale.to_model_mm` uses for buildings and the
    base plate, so everything shares one coordinate frame.
    """

    def __init__(self, heights_m: np.ndarray, origin_m: tuple[float, float], cell_size_m: float):
        self.heights_m = heights_m
        self.origin_m = origin_m
        self.cell_size_m = cell_size_m

    @property
    def shape(self) -> tuple[int, int]:
        return self.heights_m.shape

    def elevation_at(self, x_m: float, y_m: float) -> float:
        """Ground elevation at the grid point nearest to a local-meter (x, y)."""
        n_rows, n_cols = self.heights_m.shape
        col = round((x_m - self.origin_m[0]) / self.cell_size_m)
        row = round((y_m - self.origin_m[1]) / self.cell_size_m)
        col = min(max(col, 0), n_cols - 1)
        row = min(max(row, 0), n_rows - 1)
        return float(self.heights_m[row, col])


def build_height_grid(
    lidar_paths: Sequence[str | Path],
    bbox: tuple[float, float, float, float],
    cell_size_m: float = 2.0,
    bounds_m: tuple[float, float, float, float] | None = None,
) -> HeightGrid:
    """Read cached LIDAR tiles and bin ground points into a regular height grid.

    The grid covers `bounds_m` (a district's outline, FR-28), or the whole
    campus outline if not given, even though LIDAR tiles themselves cover
    extra surrounding area. Its far edges land on or just past those
    bounds, never short of them, so there is ground under the whole base;
    `quadwright.mesh.terrain.clip_to_outline` trims the excess. `bbox` is
    always the campus's, since it picks the UTM zone. `cell_size_m` is deliberately coarse --
    the finished model is tens of centimeters, so a fine-grained DEM buys
    nothing; per-cell averaging (no scipy interpolation) is plenty.
    """
    utm_crs = utm_crs_for_bbox(bbox)
    min_x, min_y, max_x, max_y = bounds_m or campus_bbox_local(bbox).bounds
    n_cols = math.ceil((max_x - min_x) / cell_size_m) + 1
    n_rows = math.ceil((max_y - min_y) / cell_size_m) + 1

    xs, ys, zs = _read_ground_points(lidar_paths, utm_crs)
    # Rounding to the nearest grid point is what centers each average on it.
    col_idx = np.rint((xs - min_x) / cell_size_m).astype(int)
    row_idx = np.rint((ys - min_y) / cell_size_m).astype(int)
    in_grid = (col_idx >= 0) & (col_idx < n_cols) & (row_idx >= 0) & (row_idx < n_rows)
    col_idx, row_idx, zs = col_idx[in_grid], row_idx[in_grid], zs[in_grid]
    if len(zs) == 0:
        raise ValueError("no ground-classified LIDAR points fall inside the campus bbox")

    sums = np.zeros((n_rows, n_cols))
    counts = np.zeros((n_rows, n_cols))
    np.add.at(sums, (row_idx, col_idx), zs)
    np.add.at(counts, (row_idx, col_idx), 1)

    heights = np.full((n_rows, n_cols), np.nan)
    has_data = counts > 0
    heights[has_data] = sums[has_data] / counts[has_data]
    _fill_empty_cells(heights)

    return HeightGrid(heights, (min_x, min_y), cell_size_m)


def ignore_ground_outside(grid: HeightGrid, outline_m: Polygon) -> HeightGrid:
    """Lift ground well outside the base up to the lowest point that's actually on it.

    The 23 mm floor (FR-22) is measured from the grid's lowest point. A
    creek beside a campus-shaped base would otherwise make the whole base
    thicker for ground that gets cut away. Points up to a cell and a half
    out still count: triangles reaching inside the outline use them.
    """
    n_rows, n_cols = grid.shape
    xs, ys = np.meshgrid(
        grid.origin_m[0] + np.arange(n_cols) * grid.cell_size_m,
        grid.origin_m[1] + np.arange(n_rows) * grid.cell_size_m,
    )
    near = shapely.contains_xy(outline_m.buffer(1.5 * grid.cell_size_m), xs, ys)
    lowest = grid.heights_m[near].min()
    return HeightGrid(np.maximum(grid.heights_m, lowest), grid.origin_m, grid.cell_size_m)


def _read_ground_points(
    lidar_paths: Sequence[str | Path], utm_crs: str
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Read every tile's ground points, reprojected into one shared local UTM frame.

    Each LAS tile carries its own CRS (for USGS 3DEP, typically a state
    plane system in US survey feet, often with a NAVD88 *feet* vertical
    datum too) in its header. pyproj's X/Y reprojection to our purely
    horizontal UTM CRS is correct, but since that target CRS has no
    vertical component, pyproj leaves Z in the source's own unit
    unchanged -- it does NOT convert feet to meters. That conversion has
    to be applied by hand using the source CRS's own vertical axis unit.
    """
    xs_parts, ys_parts, zs_parts = [], [], []
    for path in lidar_paths:
        las = laspy.read(str(path))
        ground = las.classification == GROUND_CLASSIFICATION
        if not np.any(ground):
            continue
        source_crs = las.header.parse_crs()
        transformer = pyproj.Transformer.from_crs(source_crs, utm_crs, always_xy=True)
        x, y, z = transformer.transform(
            np.asarray(las.x)[ground], np.asarray(las.y)[ground], np.asarray(las.z)[ground]
        )
        xs_parts.append(x)
        ys_parts.append(y)
        zs_parts.append(np.asarray(z) * _vertical_unit_to_meters(source_crs))

    if not xs_parts:
        return np.array([]), np.array([]), np.array([])
    return np.concatenate(xs_parts), np.concatenate(ys_parts), np.concatenate(zs_parts)


def _vertical_unit_to_meters(crs: pyproj.CRS) -> float:
    """Factor to convert a LAS CRS's raw Z values to meters.

    For a compound CRS (horizontal + vertical, as USGS 3DEP LIDAR uses),
    the vertical sub-CRS's own axis carries its unit -- read that instead
    of assuming meters. A plain 2D CRS has no vertical component, so Z is
    assumed to already be in meters (factor 1.0).
    """
    if crs.is_vertical and len(crs.sub_crs_list) > 1:
        return crs.sub_crs_list[-1].axis_info[0].unit_conversion_factor
    return 1.0


def _fill_empty_cells(heights: np.ndarray, max_passes: int = 100) -> None:
    """Fill grid cells with no ground points from their nearest valid neighbor, in place.

    Repeated one-cell dilation from the 4-neighborhood; any cell still
    empty after `max_passes` (fully enclosed by other empty cells) gets
    the grid's overall mean as a last resort.
    """
    for _ in range(max_passes):
        missing = np.isnan(heights)
        if not missing.any():
            return
        # A border of "no data" around the grid, so a cell on the edge has no
        # neighbor out there. (np.roll would hand it the opposite edge of
        # campus instead.) Copied once per pass, so each pass spreads one cell.
        padded = np.pad(heights, 1, constant_values=np.nan)
        for neighbor in (padded[:-2, 1:-1], padded[2:, 1:-1], padded[1:-1, :-2], padded[1:-1, 2:]):
            fillable = missing & ~np.isnan(neighbor) & np.isnan(heights)
            heights[fillable] = neighbor[fillable]
    heights[np.isnan(heights)] = np.nanmean(heights)
