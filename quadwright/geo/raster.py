"""A small 3D renderer with a depth buffer, for the model preview (FR-21).

matplotlib draws 3D by painting whole triangles from back to front. That
goes wrong when triangles differ a lot in size: one long triangle across
the base has a single "distance", so it is painted over buildings that
stand in front of part of it. Here every *pixel* remembers how near the
closest surface drawn so far is, and only a nearer one may replace it, so
the order of drawing doesn't matter.
"""

from __future__ import annotations

import numpy as np

# Pixels are drawn this many times finer in each direction, then averaged,
# which smooths the jagged edges.
_OVERSAMPLE = 2


def view_axes(elevation_deg: float, azimuth_deg: float) -> np.ndarray:
    """The camera's right, up, and toward-the-viewer directions, as rows of a 3x3 matrix.

    Angles mean the same as matplotlib's: azimuth -90 looks north from the
    south, and elevation 90 looks straight down.
    """
    elevation, azimuth = np.radians([elevation_deg, azimuth_deg])
    toward = np.array(
        [
            np.cos(elevation) * np.cos(azimuth),
            np.cos(elevation) * np.sin(azimuth),
            np.sin(elevation),
        ]
    )
    right = np.array([-np.sin(azimuth), np.cos(azimuth), 0.0])
    return np.array([right, np.cross(toward, right), toward])


def rasterize(
    triangles: np.ndarray,
    colors: np.ndarray,
    axes: np.ndarray,
    width_px: int,
    height_px: int,
) -> np.ndarray:
    """Draw triangles (n, 3, 3) with one RGB color each (n, 3), on white.

    The view has no perspective: sizes compare true anywhere in the picture.
    The model is scaled to fill the image and centered. Returns an
    (height, width, 3) array of colors from 0 to 1, top row first.
    """
    width, height = width_px * _OVERSAMPLE, height_px * _OVERSAMPLE
    seen = triangles @ axes.T  # now (right, up, nearness) for each corner
    flat = seen.reshape(-1, 3)[:, :2]
    low, high = flat.min(axis=0), flat.max(axis=0)
    size = np.maximum(high - low, 1e-9)
    scale = 0.98 * min(width / size[0], height / size[1])
    seen[:, :, :2] = (seen[:, :, :2] - (low + high) / 2) * scale + [width / 2, height / 2]

    image = np.ones((height, width, 3))
    nearest = np.full((height, width), -np.inf)

    # Twice each triangle's area on screen. Positive means its corners run
    # counter-clockwise, so its outside faces the viewer. The rest are the
    # far sides of solids, always hidden behind a nearer face.
    a, b, c = seen[:, 0], seen[:, 1], seen[:, 2]
    area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    # Pixel centers are at .5, so these are the first and last ones each could cover.
    first = np.maximum(np.ceil(seen[:, :, :2].min(axis=1) - 0.5), 0).astype(int)
    last = np.floor(seen[:, :, :2].max(axis=1) - 0.5).astype(int)
    last = np.minimum(last, [width - 1, height - 1])
    visible = (area > 1e-9) & np.all(first <= last, axis=1)

    for i in np.flatnonzero(visible):
        (x0, y0), (x1, y1) = first[i], last[i]
        px = np.arange(x0, x1 + 1) + 0.5
        py = np.arange(y0, y1 + 1)[:, None] + 0.5
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = seen[i].tolist()
        # Each pixel as a mix of the three corners. Inside the triangle, no
        # corner's share is negative.
        share_b = ((px - ax) * (cy - ay) - (py - ay) * (cx - ax)) / area[i]
        share_c = ((bx - ax) * (py - ay) - (by - ay) * (px - ax)) / area[i]
        share_a = 1.0 - share_b - share_c
        nearness = share_a * az + share_b * bz + share_c * cz
        window = np.s_[y0 : y1 + 1, x0 : x1 + 1]
        # A hair of tolerance, so no pixel falls between two neighbors.
        inside = (share_a >= -1e-9) & (share_b >= -1e-9) & (share_c >= -1e-9)
        draw = inside & (nearness > nearest[window])
        nearest[window][draw] = nearness[draw]
        image[window][draw] = colors[i]

    image = image.reshape(height_px, _OVERSAMPLE, width_px, _OVERSAMPLE, 3).mean(axis=(1, 3))
    return image[::-1]  # rows were counted upward from the bottom
