"""FR-19: turn a Joint's shape data into real, cuttable boss/pocket geometry."""

from dataclasses import replace

import pytest
from shapely.geometry import box

from quadwright.joinery.cut import (
    DOWEL_DIAMETER_MM,
    POCKET_DEPTH_MM,
    boss_for_joint,
    cut_pockets,
    pad_cutter_for_part,
    part_mesh,
    placed_pocket,
    pocket_cutter_for_part,
)
from quadwright.mesh.extrude import extrude_box
from quadwright.model import Joint, Part, Tier

FOOTPRINT = box(0, 0, 20, 20)
POCKET = box(1, 1, 19, 19)  # not the footprint, so tests can tell which one was used


def _tenon_joint(clearance_mm: float = 0.1) -> Joint:
    return Joint(
        kind="tenon",
        clearance_mm=clearance_mm,
        tenon_shape=POCKET.buffer(-clearance_mm),
        pocket_shape=POCKET,
    )


def _dowel_joint(clearance_mm: float = 0.1) -> Joint:
    return Joint(kind="dowels", clearance_mm=clearance_mm, dowel_points=((5.0, 10.0), (15.0, 10.0)))


def _part(joint: Joint, position_on_base: tuple[float, float] = (100.0, 50.0)) -> Part:
    return Part(
        id="part-0000",
        building_ids=("way/1",),
        footprint_local=FOOTPRINT,
        height_mm=30.0,
        tier=Tier.BLOCK,
        position_on_base=position_on_base,
        joint=joint,
        seat_mm=6.0,
    )


def test_fr19_tenon_boss_sits_below_the_part_and_overshoots_into_it():
    boss = boss_for_joint(_tenon_joint())
    assert boss.bounds[0][2] == pytest.approx(-POCKET_DEPTH_MM)
    assert boss.bounds[1][2] > 0  # overshoots past z=0, into the part's box


def test_fr19_dowel_boss_has_two_separate_pins():
    boss = boss_for_joint(_dowel_joint())
    assert len(boss.split()) == 2


def test_fr19_boss_unions_cleanly_onto_the_part():
    box_mesh = extrude_box(FOOTPRINT, height_mm=30.0)
    part_mesh = box_mesh.union(boss_for_joint(_tenon_joint()))
    assert part_mesh.is_watertight
    assert part_mesh.volume > box_mesh.volume


def test_fr19_pocket_cutter_uses_the_joint_s_pocket_at_the_part_s_position():
    part = _part(_tenon_joint())
    cutter = pocket_cutter_for_part(part)
    offset_x, offset_y = part.position_on_base
    assert cutter.bounds[0][:2] == pytest.approx((offset_x + 1.0, offset_y + 1.0))
    assert cutter.bounds[1][:2] == pytest.approx((offset_x + 19.0, offset_y + 19.0))


def test_fr19_dowel_pocket_cutter_has_two_separate_holes():
    part = _part(_dowel_joint())
    cutter = pocket_cutter_for_part(part)
    assert len(cutter.split()) == 2


def test_fr19_pocket_cutter_subtracts_cleanly_from_the_base():
    base = extrude_box(box(0, 0, 400, 400), height_mm=6.0)
    part = _part(_tenon_joint(), position_on_base=(100.0, 100.0))
    pocketed = base.difference(pocket_cutter_for_part(part))
    assert pocketed.is_watertight
    assert pocketed.volume < base.volume


def test_fr19_dowel_boss_pin_is_smaller_than_the_matching_pocket_hole():
    clearance_mm = 0.3
    boss_radius_mm = DOWEL_DIAMETER_MM / 2 - clearance_mm
    pin = boss_for_joint(_dowel_joint(clearance_mm)).split()[0]
    pin_radius_mm = (pin.bounds[1][0] - pin.bounds[0][0]) / 2
    assert pin_radius_mm == pytest.approx(boss_radius_mm, abs=1e-3)

    part = _part(_dowel_joint(clearance_mm))
    hole = pocket_cutter_for_part(part).split()[0]
    hole_radius_mm = (hole.bounds[1][0] - hole.bounds[0][0]) / 2
    assert hole_radius_mm == pytest.approx(DOWEL_DIAMETER_MM / 2, abs=1e-3)
    assert pin_radius_mm < hole_radius_mm


def test_fr34_placed_pocket_falls_back_to_the_footprint_without_a_pocket():
    assert placed_pocket(_part(_tenon_joint())).bounds == (101, 51, 119, 69)
    assert placed_pocket(_part(_dowel_joint())).bounds == (100, 50, 120, 70)


def test_fr34_part_mesh_is_one_solid_with_the_tenon_below():
    part = _part(_tenon_joint())
    mesh = part_mesh(part)
    assert mesh.is_watertight
    assert mesh.bounds[0][2] == pytest.approx(-POCKET_DEPTH_MM)
    assert mesh.bounds[1][2] == pytest.approx(part.height_mm)


def test_fr34_cut_pockets_removes_each_pocket_and_nothing_else():
    base = extrude_box(box(0, 0, 200, 200), 23.0)
    cut = cut_pockets(base, [replace(_part(_tenon_joint()), seat_mm=23.0)])
    assert base.volume - cut.volume == pytest.approx(POCKET.area * POCKET_DEPTH_MM)
    assert cut_pockets(base, []) is base


def test_fr24_pad_cutter_clears_everything_above_the_seat():
    part = replace(_part(_tenon_joint()), pad_shape=FOOTPRINT.buffer(2, join_style="mitre"))
    cutter = pad_cutter_for_part(part, sky_mm=30.0)
    assert cutter.bounds.ravel().tolist() == pytest.approx([98, 48, 6, 122, 72, 30])
