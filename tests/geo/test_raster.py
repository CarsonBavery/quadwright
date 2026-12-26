"""FR-21: the model preview shows the nearest surface at every pixel."""

import numpy as np
import pytest
import trimesh

from quadwright.geo.raster import rasterize, view_axes

RED, BLUE = [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]


def _colored(*boxes):
    triangles = np.concatenate([mesh.triangles for mesh, _ in boxes])
    return triangles, np.concatenate([np.tile(rgb, (len(m.faces), 1)) for m, rgb in boxes])


def test_fr21_view_axes_point_where_matplotlibs_do():
    from_south = view_axes(0, -90)
    assert from_south == pytest.approx(np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]]))
    assert view_axes(90, -90)[2] == pytest.approx([0, 0, 1])  # straight down
    tilted = view_axes(35, -60)
    assert tilted @ tilted.T == pytest.approx(np.eye(3))


@pytest.mark.parametrize("building_first", [True, False])
def test_fr21_small_building_is_not_painted_over_by_a_big_base(building_first):
    # B4: the base's two huge top triangles used to be drawn over buildings.
    base = (trimesh.creation.box(bounds=[[0, 0, 0], [100, 100, 10]]), RED)
    building = (trimesh.creation.box(bounds=[[5, 5, 10], [15, 15, 20]]), BLUE)
    order = [building, base] if building_first else [base, building]
    image = rasterize(*_colored(*order), view_axes(90, -90), 200, 200)
    assert image.shape == (200, 200, 3)
    # From above, x runs right and y runs up, so (10, 10) is near the bottom left.
    assert image[180, 20] == pytest.approx(BLUE)
    assert image[100, 100] == pytest.approx(RED)
    assert (image[..., 2] > 0.5).sum() == pytest.approx(
        200 * 200 * 0.98**2 * 0.01 + 200 * 200 * (1 - 0.98**2), rel=0.05
    )  # the building's 1% of the base, plus the white border


def test_fr21_no_cracks_between_neighboring_triangles():
    ball = trimesh.creation.icosphere(subdivisions=4)
    image = rasterize(*_colored((ball, RED)), view_axes(35, -60), 200, 200)
    y, x = np.mgrid[:200, :200] + 0.5
    middle = np.hypot(x - 100, y - 100) < 90
    assert image[middle] == pytest.approx(np.tile(RED, (middle.sum(), 1)))
