"""FR-25: joint outlines a round bit can cut, on both the pocket and the tenon."""

import pytest
from shapely.geometry import MultiPolygon, Polygon, box

from quadwright.joinery.milling import (
    body_outline,
    can_twist,
    has_room_for_bit,
    joint_outline,
    outside_as_milled,
    pocket_as_milled,
    tenon_fits,
)

BIT = 3.175
RADIUS = BIT / 2
CLEARANCE = 0.15
L_SHAPE = Polygon([(0, 0), (30, 0), (30, 10), (10, 10), (10, 30), (0, 30)])
U_SHAPE = box(0, 0, 30, 30).difference(box(10, 10, 20, 30))
# Two rooms joined by a corridor the bit can't enter.
DUMBBELL = box(0, 0, 12, 12).union(box(12, 5, 18, 6)).union(box(18, 0, 30, 12))


def test_fr25_pockets_and_tenons_are_rounded_at_opposite_corners():
    assert pocket_as_milled(L_SHAPE, RADIUS).area < L_SHAPE.area  # can't reach into corners
    assert outside_as_milled(L_SHAPE, RADIUS).area > L_SHAPE.area  # wood left in the notch


def test_fr25_square_tenon_jams_and_rounding_only_the_pocket_is_not_enough():
    assert not tenon_fits(L_SHAPE, L_SHAPE.buffer(-CLEARANCE, join_style="mitre"), RADIUS)
    pocket_only = pocket_as_milled(L_SHAPE, RADIUS + 0.02)
    assert not tenon_fits(pocket_only, pocket_only.buffer(-CLEARANCE), RADIUS)


@pytest.mark.parametrize(
    "footprint",
    [box(0, 0, 20, 12), box(0, 0, 3.3, 3.3), L_SHAPE, U_SHAPE, DUMBBELL],
    ids=["box", "tiny", "L", "U", "dumbbell"],
)
@pytest.mark.parametrize("bit_mm", [BIT, 1.0])
def test_fr25_joint_fits_and_stays_hidden_under_the_part(footprint, bit_mm):
    body = body_outline(footprint, bit_mm)
    outline = joint_outline(body, CLEARANCE, bit_mm)
    assert not outline.is_empty
    assert tenon_fits(outline, outline.buffer(-CLEARANCE), bit_mm / 2)
    assert body.buffer(0.01).contains(outline)


def test_fr25_body_keeps_outside_corners_and_fillets_notches():
    square = box(0, 0, 20, 12)
    assert body_outline(square, BIT).symmetric_difference(square).area < 1e-3
    body = body_outline(L_SHAPE, BIT)
    assert body.bounds == pytest.approx(L_SHAPE.bounds, abs=1e-3)
    assert body.area > L_SHAPE.area


def test_fr25_a_corridor_too_thin_for_the_bit_leaves_two_pegs():
    outline = joint_outline(body_outline(DUMBBELL, BIT), CLEARANCE, BIT)
    assert isinstance(outline, MultiPolygon) and len(outline.geoms) == 2


def test_fr25_pegs_too_close_for_the_bit_become_one():
    # Squares touching at a corner: the bit can cut both pockets but can't
    # get between the pegs, so a two-peg tenon would keep a web of wood.
    pair = box(0, 0, 12, 12).union(box(11, 11, 20, 20))
    body = body_outline(pair, BIT)
    split = pocket_as_milled(body, RADIUS + 0.02)
    outline = joint_outline(body, CLEARANCE, BIT)
    assert tenon_fits(outline, outline.buffer(-CLEARANCE), RADIUS)
    if isinstance(split, MultiPolygon):
        assert outline.area < split.area


def test_fr25_overlapping_pegs_at_a_narrow_waist_become_one():
    # A small building on UW-Madison: 2.9 mm across the middle. The bit can't
    # pass through, but the round pockets on either side still overlap.
    west = [(0, 0.15), (0.08, 1.88), (0.79, 2.53), (1.01, 2.95), (1.1, 3.42), (0.93, 4.19)]
    north = [(0.65, 4.58), (0.23, 4.98), (0.3, 6.67), (4.38, 6.48)]
    east = [(4.31, 4.95), (4.16, 4.41), (4.05, 2.05), (4.14, 1.54), (4.07, 0)]
    waist = Polygon(west + north + east)
    body = body_outline(waist, BIT)
    both = pocket_as_milled(body, RADIUS + 0.02)
    assert isinstance(both, Polygon)  # they look like one peg, but it doesn't fit
    assert not tenon_fits(both, both.buffer(-CLEARANCE), RADIUS)
    pocket = joint_outline(body, CLEARANCE, BIT)
    assert tenon_fits(pocket, pocket.buffer(-CLEARANCE), RADIUS)
    assert body.buffer(0.01).contains(pocket)


def test_fr25_room_for_the_bit_is_about_the_shape_not_its_bounding_box():
    diagonal = Polygon([(0, 0), (1, 0), (20, 19), (20, 20), (19, 20), (0, 1)])
    assert not has_room_for_bit(diagonal, BIT)
    assert has_room_for_bit(box(0, 0, 4, 4), BIT)


def test_fr25_only_nearly_round_tenons_can_twist():
    for size, twists in ((3.4, True), (20, False)):
        outline = joint_outline(box(0, 0, size, size), CLEARANCE, BIT)
        assert can_twist(outline.buffer(-CLEARANCE), outline, RADIUS) is twists
