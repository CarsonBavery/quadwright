"""FR-26: each rule catches the problem it's for, and a sound kit passes."""

from dataclasses import replace

import pytest
import trimesh
from shapely.geometry import Polygon, box

from quadwright.check.rules import check_kit, pocket_as_milled, tenon_as_milled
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
    pockets_cut=True,
)
# "bottom" isn't a face Setup knows yet (that's M18), but the rule accepts it.
SETUPS = (Setup(0, "top"), Setup(1, "bottom"))
L_SHAPE = Polygon([(0, 0), (30, 0), (30, 10), (10, 10), (10, 30), (0, 30)])


def _rounded(shape):
    """A footprint with every corner, inside and out, rounded to just over the bit's radius."""
    r = RADIUS + 0.02
    return shape.buffer(r, quad_segs=32).buffer(-2 * r, quad_segs=32).buffer(r, quad_segs=32)


def _part(footprint, at=(10.0, 10.0), id="part-0000", joint=None, setups=SETUPS) -> Part:
    joint = joint or Joint("tenon", 0.15, tenon_shape=footprint.buffer(-0.15, join_style="mitre"))
    return Part(id, ("way/1",), footprint, 8.0, Tier.BLOCK, at, joint=joint, setups=setups)


def _kit(*parts, base=None, fab=FAB, outputs=()) -> Kit:
    return Kit("test", base or box(0, 0, 100, 80), list(parts), fab=fab, outputs=outputs)


def _rules(kit, out_dir="unused"):
    return {f.rule for f in check_kit(kit, out_dir)}


@pytest.mark.parametrize("shape", [box(0, 0, 20, 12), L_SHAPE], ids=["box", "L"])
def test_fr26_a_kit_rounded_to_the_bit_passes(shape):
    assert check_kit(_kit(_part(_rounded(shape))), "unused") == []


def test_fr26_square_corners_do_not_fit():
    assert _rules(_kit(_part(box(0, 0, 20, 12)))) == {"tenon-doesnt-fit"}


def test_fr26_rounding_only_the_outside_corners_is_not_enough_for_an_l_shape():
    outside_only = L_SHAPE.buffer(-RADIUS - 0.02).buffer(RADIUS + 0.02, quad_segs=32)
    assert _rules(_kit(_part(outside_only))) == {"tenon-doesnt-fit"}


def test_fr26_as_milled_shapes_round_opposite_corners():
    assert pocket_as_milled(L_SHAPE, RADIUS).area < L_SHAPE.area  # bit can't reach corners
    assert tenon_as_milled(L_SHAPE, RADIUS).area > L_SHAPE.area  # wood left in the notch


@pytest.mark.parametrize(
    "shape, message",
    [
        (Polygon([(0, 0), (1, 0), (20, 19), (20, 20), (19, 20), (0, 1)]), "doesn't fit anywhere"),
        (box(0, 0, 10, 10).union(box(10, 4, 14, 5)).union(box(14, 0, 24, 10)), "into 2"),
        (box(0, 0, 10, 10).union(box(10, 4, 30, 5)), "can't reach"),
    ],
    ids=["diagonal sliver", "two rooms joined by a neck", "thin wing"],
)
def test_fr26_pockets_the_bit_cannot_cut(shape, message):
    findings = check_kit(_kit(_part(shape)), "unused")
    assert [f.rule for f in findings] == ["pocket-uncuttable"]
    assert message in findings[0].message


def test_fr26_base_outline_can_be_any_shape():
    part = _part(_rounded(box(0, 0, 12, 12)), at=(50.0, 50.0))
    l_base = Polygon([(0, 0), (100, 0), (100, 40), (40, 40), (40, 80), (0, 80)])

    assert _rules(_kit(part)) == set()  # inside the rectangle...
    assert _rules(_kit(part, base=l_base)) == {"off-base"}  # ...but in the L's empty corner


def test_fr26_overlaps_are_errors_and_thin_walls_are_warnings():
    shape = _rounded(box(0, 0, 12, 12))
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
    shape = _rounded(box(0, 0, 12, 12))
    empty = Joint("tenon", 0.15, tenon_shape=Polygon())
    assert _rules(_kit(_part(shape, joint=empty))) == {"joint-off-part"}
    outside = Joint("tenon", 0.15, tenon_shape=shape.buffer(1))
    assert "joint-off-part" in _rules(_kit(_part(shape, joint=outside)))
    assert "no-joint" in _rules(_kit(replace(_part(shape), joint=None)))


def test_fr26_the_underside_needs_its_own_setup():
    part = _part(_rounded(box(0, 0, 12, 12)), setups=(Setup(0, "top"),))
    assert _rules(_kit(part)) == {"no-bottom-setup"}


@pytest.mark.parametrize(
    "change, rule",
    [
        ({"tool_type": "v_bit"}, "tool-type"),
        ({"pockets_cut": False}, "no-pockets"),
        ({"pocket_depth_mm": 23.0}, "pocket-depth"),
    ],
)
def test_fr26_whole_kit_rules(change, rule):
    part = _part(_rounded(box(0, 0, 12, 12)))
    assert _rules(_kit(part, fab=replace(FAB, **change))) == {rule}


def test_fr26_an_empty_kit_does_not_pass():
    assert _rules(_kit()) == {"no-parts"}


def test_fr26_stl_rules(tmp_path):
    kit = _kit(_part(_rounded(box(0, 0, 12, 12))), outputs=("part_stl", "base_stl"))
    parts_dir = tmp_path / "parts"
    parts_dir.mkdir()
    assert _rules(kit, tmp_path) == {"stl-missing"}

    slab = trimesh.creation.box(bounds=[[0, 0, 0], [100, 80, 23]])
    slab.export(tmp_path / "base.stl")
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
    trimesh.creation.box(bounds=[[0, 0, 0], [97, 80, 23]]).export(tmp_path / "base.stl")
    assert _rules(kit, tmp_path) == {"base-too-small"}


def test_fr26_needs_fab_settings():
    with pytest.raises(ValueError, match="fab settings"):
        check_kit(_kit(fab=None), "unused")
