"""FR-04: render building footprints to a PNG. FR-15: the elevation grid. FR-21: the 3D model."""

from pathlib import Path

import numpy as np
import pytest
import trimesh
from shapely.geometry import box

from quadwright.config import Heights
from quadwright.export.scene import build_campus_scene, place_buildings
from quadwright.geo.footprints import load_buildings
from quadwright.geo.render import (
    _cut_block,
    render_footprints,
    render_heightmap,
    render_layout,
    render_model,
)
from quadwright.mesh.extrude import build_base_plate
from quadwright.mesh.terrain import FlatGround
from quadwright.model import Building, Kit, Part, Tier
from quadwright.resolve.terrain import HeightGrid

FIXTURE = Path(__file__).parents[1] / "fixtures" / "sample_buildings.geojson"
EXAMPLE_BBOX = (-80.000, 35.000, -79.990, 35.008)


def test_fr04_writes_a_nonempty_png(tmp_path):
    buildings = load_buildings(FIXTURE, EXAMPLE_BBOX, Heights())
    out_path = tmp_path / "footprints.png"

    render_footprints(buildings, out_path)

    assert out_path.exists()
    assert out_path.stat().st_size > 0


def test_fr15_writes_a_nonempty_heightmap_png(tmp_path):
    grid = HeightGrid(
        np.array([[100.0, 110.0], [105.0, 120.0]]), origin_m=(0.0, 0.0), cell_size_m=10.0
    )
    out_path = tmp_path / "heightmap.png"

    render_heightmap(grid, out_path)

    assert out_path.exists()
    assert out_path.stat().st_size > 0


def test_fr15_creates_parent_directories(tmp_path):
    grid = HeightGrid(np.array([[100.0, 110.0]]), origin_m=(0.0, 0.0), cell_size_m=10.0)
    nested = tmp_path / "outputs" / "example-university" / "heightmap.png"

    render_heightmap(grid, nested)

    assert nested.exists()


def test_fr21_writes_a_nonempty_model_png(tmp_path):
    buildings = [Building("a", box(10, 10, 20, 20)), Building("b", box(30, 30, 35, 40))]
    placed = place_buildings(
        buildings,
        {b.osm_id: b.footprint for b in buildings},
        {"a": 5.0, "b": 8.0},
        [],
        FlatGround(6.0),
    )
    scene = build_campus_scene(build_base_plate(box(0, 0, 50, 50)), placed)
    out_path = tmp_path / "model.png"

    render_model(scene, out_path, title="test campus")

    assert out_path.stat().st_size > 0


def test_fr34_writes_a_nonempty_layout_png(tmp_path):
    part = Part("part-0000", ("way/1",), box(0, 0, 10, 10), 5.0, Tier.BLOCK, (12, 12))
    out_path = tmp_path / "new" / "layout.png"

    render_layout(Kit("demo", box(0, 0, 40, 40), [part]), out_path)

    assert out_path.stat().st_size > 0


def test_fr21_close_up_is_a_clean_block_cut_from_the_solid():
    slab = trimesh.creation.box(bounds=[[0, 0, 0], [100, 80, 23]])
    low, high = np.array([10.0, 10.0]), np.array([40.0, 30.0])
    piece = _cut_block(slab, low, high)
    assert piece.is_watertight
    assert piece.volume == pytest.approx(30 * 20 * 23)
    assert _cut_block(slab, np.array([-5.0, -5.0]), np.array([200.0, 200.0])) is slab
    assert _cut_block(slab, np.array([200.0, 0.0]), np.array([300.0, 50.0])) is None
