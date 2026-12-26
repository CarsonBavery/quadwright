"""FR-26: each rule catches the problem it's for, and a sound kit passes."""

from dataclasses import replace

import pytest
import trimesh
from shapely.geometry import Polygon, box

from quadwright.check.rules import check_kit
from quadwright.joinery.cut import pocket_cutter_for_part
from quadwright.joinery.milling import body_outline, joint_outline
from quadwright.model import FabSpec, Joint, Kit, Part, Setup, Tier

RADIUS = 1.5875
FAB = FabSpec(
    tool_diameter_mm=2 * RADIUS,
    tool_type="flat_end_mill",
    scale_mm_per_m=0.4,
    vertical_exaggeration=1.5,
    base_floor_mm=23.0,
    pocket_depth_mm=2.0,
    dowel_diameter_mm=4.0,
)
SETUPS = (Setup(0, "top"), Setup(1, "bottom"))
L_SHAPE = Polygon([(0, 0), (30, 0), (30, 10), (10, 10), (10, 30), (0, 30)])


def _joint(pocket, clearance_mm: float = 0.15) -> Joint:
    tenon = pocket.buffer(-clearance_mm, join_style="mitre")
    return Joint("tenon", clearance_mm, tenon_shape=tenon, pocket_shape=pocket)


def _part(footprint, at=(10.0, 10.0), id="part-0000", joint=None, setups=SETUPS) -> Part:
    """A part as build_parts makes it, unless given a joint of its own."""
    body = body_outline(footprint, 2 * RADIUS)
    joint = joint or _joint(joint_outline(body, 0.15, 2 * RADIUS))
    return Part(id, ("way/1",), body, 8.0, Tier.BLOCK, at, joint=joint, setups=setups)


def _kit(*parts, base=None, fab=FAB, outputs=()) -> Kit:
    return Kit("test", base or box(0, 0, 100, 80), list(parts), fab=fab, outputs=outputs)


def _rules(kit, out_dir="unused"):
    return {f.rule for f in check_kit(kit, out_dir)}


@pytest.mark.parametrize("shape", [box(0, 0, 20, 12), L_SHAPE], ids=["box", "L"])
def test_fr26_a_part_rounded_for_the_bit_passes(shape):
    assert check_kit(_kit(_part(shape)), "unused") == []


def test_fr26_square_joints_do_not_fit():
    square = box(0, 0, 20, 12)
    assert _rules(_kit(_part(square, joint=_joint(square)))) == {"tenon-doesnt-fit"}


def test_fr26_a_pocket_with_no_room_for_the_bit():
    slot = box(5, 5, 15, 7)
    assert _rules(_kit(_part(box(0, 0, 20, 12), joint=_joint(slot)))) == {"pocket-uncuttable"}


def test_fr26_a_notch_the_bit_cannot_cut_is_reported():
    part = replace(_part(L_SHAPE), footprint_local=L_SHAPE)  # skipping body_outline
    assert "body-uncuttable" in _rules(_kit(part))


def test_fr26_small_tenons_and_twisting_parts_are_warnings():
    corner_peg = _joint(joint_outline(box(0, 0, 8, 8), 0.15, 2 * RADIUS))
    findings = check_kit(_kit(_part(box(0, 0, 20, 12), joint=corner_peg)), "unused")
    assert [(f.rule, f.severity) for f in findings] == [("small-tenon", "warning")]

    # 3.4 mm square, cut with a 3.175 mm bit: its tenon is all but a circle.
    findings = check_kit(_kit(_part(box(0, 0, 3.4, 3.4))), "unused")
    assert [(f.rule, f.severity) for f in findings] == [("can-twist", "warning")]


def test_fr26_base_outline_can_be_any_shape():
    part = _part(box(0, 0, 12, 12), at=(50.0, 50.0))
    l_base = Polygon([(0, 0), (100, 0), (100, 40), (40, 40), (40, 80), (0, 80)])

    assert _rules(_kit(part)) == set()  # inside the rectangle...
    assert _rules(_kit(part, base=l_base)) == {"off-base"}  # ...but in the L's empty corner


def test_fr26_overlaps_are_errors_and_thin_walls_are_warnings():
    shape = box(0, 0, 12, 12)
    first = _part(shape)
    near = _part(shape, at=(22.6, 10.0), id="part-0001")
    over = _part(shape, at=(20.0, 10.0), id="part-0001")
    clear = _part(shape, at=(25.0, 10.0), id="part-0001")

    assert [(f.rule, f.severity) for f in check_kit(_kit(first, near), "x")] == [
        ("thin-wall", "warning")
    ]
    assert [(f.rule, f.severity) for f in check_kit(_kit(first, over), "x")] == [
        ("overlap", "error")
    ]
    assert check_kit(_kit(first, clear), "x") == []


def test_fr26_dowel_rules():
    shape = box(0, 0, 20, 6)
    good = Joint("dowels", 0.15, dowel_points=((5.0, 3.0), (15.0, 3.0)))
    hanging = Joint("dowels", 0.15, dowel_points=((0.0, 3.0), (15.0, 3.0)))

    assert _rules(_kit(_part(shape, joint=good))) == set()
    assert _rules(_kit(_part(shape, joint=hanging))) == {"joint-off-part"}
    small_holes = replace(FAB, dowel_diameter_mm=3.0)
    assert _rules(_kit(_part(shape, joint=good), fab=small_holes)) == {"dowel-hole"}


def test_fr26_tenon_must_exist_and_stay_under_the_part():
    shape = box(0, 0, 12, 12)
    empty = Joint("tenon", 0.15, tenon_shape=Polygon(), pocket_shape=shape)
    assert _rules(_kit(_part(shape, joint=empty))) == {"joint-off-part"}
    outside = _joint(shape.buffer(1))
    assert "joint-off-part" in _rules(_kit(_part(shape, joint=outside)))
    assert "no-joint" in _rules(_kit(replace(_part(shape), joint=None)))


def test_fr26_the_underside_needs_its_own_setup():
    part = _part(box(0, 0, 12, 12), setups=(Setup(0, "top"),))
    assert _rules(_kit(part)) == {"no-bottom-setup"}


@pytest.mark.parametrize(
    "change, rule",
    [
        ({"tool_type": "v_bit"}, "tool-type"),
        ({"pocket_depth_mm": 23.0}, "pocket-depth"),
    ],
)
def test_fr26_whole_kit_rules(change, rule):
    part = _part(box(0, 0, 12, 12))
    assert _rules(_kit(part, fab=replace(FAB, **change))) == {rule}


def test_fr26_an_empty_kit_does_not_pass():
    assert _rules(_kit()) == {"no-parts"}


def test_fr26_stl_rules(tmp_path):
    part = replace(_part(box(0, 0, 12, 12)), seat_mm=23.0)
    pocket = pocket_cutter_for_part(part)
    kit = _kit(part, outputs=("part_stl", "base_stl"))
    parts_dir = tmp_path / "parts"
    parts_dir.mkdir()
    assert _rules(kit, tmp_path) == {"stl-missing"}

    slab = trimesh.creation.box(bounds=[[0, 0, 0], [100, 80, 23]])
    slab.difference(pocket).export(tmp_path / "base.stl")
    cube = trimesh.creation.box(extents=[12, 12, 8])
    cube.export(parts_dir / "part-0000.stl")
    assert _rules(kit, tmp_path) == set()

    cube.export(parts_dir / "part-0001.stl")  # a part this kit doesn't have
    assert _rules(kit, tmp_path) == {"stl-leftover"}
    (parts_dir / "part-0001.stl").unlink()

    two = trimesh.util.concatenate([cube, cube.copy().apply_translation([50, 0, 0])])
    two.export(parts_dir / "part-0000.stl")
    assert [f.message for f in check_kit(kit, tmp_path)] == ["part-0000.stl is 2 separate bodies"]

    open_mesh = trimesh.Trimesh(cube.vertices, cube.faces[1:])
    open_mesh.export(parts_dir / "part-0000.stl")
    assert [f.message for f in check_kit(kit, tmp_path)] == ["part-0000.stl is not watertight"]

    cube.export(parts_dir / "part-0000.stl")
    short = trimesh.creation.box(bounds=[[0, 0, 0], [97, 80, 23]])
    short.difference(pocket).export(tmp_path / "base.stl")
    assert _rules(kit, tmp_path) == {"base-too-small"}


def test_fr26_needs_fab_settings():
    with pytest.raises(ValueError, match="fab settings"):
        check_kit(_kit(fab=None), "unused")


def _seated_rules(tmp_path, part, *cut_away, pocket=True, ground_mm=26) -> set[str]:
    """Findings for one part, against a block with these boxes (and its pocket) cut out."""
    part = replace(part, seat_mm=23.0)
    cutters = [trimesh.creation.box(bounds=bounds) for bounds in cut_away]
    if pocket:
        cutters.append(pocket_cutter_for_part(part))
    block = trimesh.creation.box(bounds=[[0, 0, 0], [100, 80, ground_mm]])
    block.difference(cutters).export(tmp_path / "base.stl")
    return _rules(_kit(part, outputs=("base_stl",)), tmp_path)


def test_fr24_check_looks_for_room_for_the_part_in_the_real_base(tmp_path):
    part = _part(box(0, 0, 12, 12))  # stands at 10..22, 23 mm up, in ground 26 mm high
    roomy = [[8, 8, 23], [24, 24, 50]]
    assert _seated_rules(tmp_path, part, roomy) == set()
    # Exactly the building's size: the bit can't clear its square corners.
    assert _seated_rules(tmp_path, part, [[10, 10, 23], [22, 22, 50]]) == {"part-blocked"}
    assert _seated_rules(tmp_path, part, roomy, pocket=False) == {"joint-blocked"}
    # A neighbor's deeper cut reaching under one side of the part.
    undercut = [[8, 8, 20], [10.8, 24, 50]]
    assert _seated_rules(tmp_path, part, roomy, undercut) == {"unsupported"}


def test_fr24_check_warns_when_the_hill_is_higher_than_the_roof(tmp_path):
    part = _part(box(0, 0, 12, 12))  # 8 mm tall, so its roof is at 31 mm
    roomy = [[8, 8, 23], [24, 24, 50]]
    assert _seated_rules(tmp_path, part, roomy, ground_mm=35) == {"buried"}
