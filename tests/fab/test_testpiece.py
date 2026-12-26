"""FR-34: a small trial cut made of a kit's own riskiest parts."""

from dataclasses import replace

import pytest
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from quadwright.fab.testpiece import MARGIN_MM, build_cut_sheet, build_test_piece
from quadwright.joinery.cut import placed_pocket
from quadwright.joinery.milling import body_outline
from quadwright.joinery.tenons import build_joint
from quadwright.model import FabSpec, Kit, Part, Setup, Tier

BIT = 3.175
FAB = FabSpec(
    tool_type="flat_end_mill",
    tool_diameter_mm=BIT,
    scale_mm_per_m=0.35,
    vertical_exaggeration=1.0,
    pocket_depth_mm=2.0,
    dowel_diameter_mm=3.0,
    base_floor_mm=23.0,
)
L_SHAPE = Polygon([(0, 0), (30, 0), (30, 10), (10, 10), (10, 30), (0, 30)])


def _part(id, footprint, at, height_mm=8.0) -> Part:
    body = body_outline(footprint, BIT)
    joint = build_joint(body, "maple", clearance_mm=0.15, tool_diameter_mm=BIT)
    setups = (Setup(0, "top"), Setup(1, "bottom"))
    return Part(id, ("way/1",), body, height_mm, Tier.BLOCK, at, joint=joint, setups=setups)


PARTS = [
    _part("left", box(0, 0, 20, 10), (100, 100)),
    _part("right", box(0, 0, 20, 10), (120.6, 103)),
    _part("tiny", box(0, 0, 3.4, 3.4), (200, 100)),
    _part("notched", L_SHAPE, (250, 100)),
    _part("tower", box(0, 0, 10, 10), (300, 100), height_mm=40),
    _part("plain", box(0, 0, 20, 20), (350, 100)),
    _part("huge", box(0, 0, 90, 20), (100, 200), height_mm=200),
]


def _kit(parts=PARTS, fab=FAB) -> Kit:
    return Kit("demo", box(0, 0, 500, 300), list(parts), fab=fab)


def test_fr34_picks_the_riskiest_part_of_each_kind():
    piece = build_test_piece(_kit())
    assert [p.id for p in piece.kit.parts] == ["left", "right", "tiny", "notched", "tower"]
    assert "0.60 mm" in piece.questions["left"]
    assert set(piece.questions) == {p.id for p in piece.kit.parts}


def test_fr34_neighbors_keep_their_spacing_and_the_rest_are_spread_out():
    piece = build_test_piece(_kit())
    left, right, *others = piece.kit.parts
    assert right.position_on_base[0] - left.position_on_base[0] == pytest.approx(20.6)
    assert right.position_on_base[1] - left.position_on_base[1] == pytest.approx(3)
    pockets = [placed_pocket(p) for p in piece.kit.parts]
    for i, _ in enumerate(others, start=2):
        rest = unary_union(pockets[:i] + pockets[i + 1 :])
        assert pockets[i].distance(rest) >= MARGIN_MM - 0.01
    assert piece.kit.base_plate.buffer(-MARGIN_MM + 0.01).contains(unary_union(pockets))


def test_fr34_board_is_flat_even_for_a_terrain_kit():
    on_a_hill = [replace(p, seat_mm=40.0, pad_shape=p.footprint_local.buffer(2)) for p in PARTS]
    piece = build_test_piece(_kit(on_a_hill))
    assert {(p.seat_mm, p.pad_shape) for p in piece.kit.parts} == {(23.0, None)}


def test_fr34_works_with_a_single_part_and_no_near_neighbors():
    assert [p.id for p in build_test_piece(_kit(PARTS[5:6])).kit.parts] == ["plain"]
    far_apart = build_test_piece(_kit([PARTS[4], PARTS[5]]))
    assert not any("strip of base" in q for q in far_apart.questions.values())


def test_fr34_explains_why_it_cannot_make_one():
    with pytest.raises(ValueError, match="no fab settings"):
        build_test_piece(_kit(fab=None))
    with pytest.raises(ValueError, match="no part with a tenon"):
        build_test_piece(_kit(PARTS[-1:]))


def test_fr34_cut_sheet_lists_every_part_with_its_full_height():
    piece = build_test_piece(_kit())
    sheet = build_cut_sheet(piece, "walnut")
    assert all(f"parts/{p.id}.stl" in sheet for p in piece.kit.parts)
    assert "10.0 x 10.0 x 42.0 mm including the tenon" in sheet  # 40 plus a 2 mm tenon
    assert "walnut" in sheet and "3.175 mm flat end mill" in sheet
