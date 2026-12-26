"""FR-24: landing pads and pockets on sloping ground."""

import numpy as np
import pytest
from shapely.affinity import translate
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from quadwright.joinery.cut import cut_pockets, part_mesh
from quadwright.joinery.milling import body_outline, pocket_as_milled
from quadwright.joinery.seating import MIN_WALL_MM, apron_mm, placed_body, seat_parts
from quadwright.joinery.tenons import build_joint
from quadwright.mesh.terrain import FlatGround, GroundHeightLookup, build_terrain_plate
from quadwright.model import Part, Tier
from quadwright.resolve.terrain import HeightGrid

BIT = 3.175
L_SHAPE = Polygon([(0, 0), (30, 0), (30, 10), (10, 10), (10, 30), (0, 30)])
# Rises 1 mm for every 10 mm east, from 23 mm at x=0; 100 mm square.
GRID = HeightGrid(np.tile(np.arange(11.0), (11, 1)), (0.0, 0.0), 10.0)
SLOPE = GroundHeightLookup(GRID, 1.0, 1.0, 23.0)


def _part(footprint, at, id="part-0000") -> Part:
    body = body_outline(footprint, BIT)
    return Part(id, (id,), body, 8.0, Tier.BLOCK, at, joint=build_joint(body, "maple", 0.15, BIT))


def test_fr24_flat_ground_needs_no_pads():
    [part] = seat_parts([_part(L_SHAPE, (20, 20))], FlatGround(23.0), BIT)
    assert (part.seat_mm, part.pad_shape, part.height_mm) == (23.0, None, 8.0)
    assert seat_parts([], FlatGround(23.0), BIT) == []


def test_fr24_a_part_sits_level_with_its_lowest_ground():
    [part] = seat_parts([_part(L_SHAPE, (20, 20))], SLOPE, BIT)
    assert part.seat_mm == pytest.approx(25.0)
    assert part.height_mm == 8.0
    # Room for the bit all the way around, and the bit can cut all of the pad.
    assert part.pad_shape.buffer(0.01).contains(part.footprint_local.buffer(apron_mm(BIT)))
    cuttable = pocket_as_milled(part.pad_shape, BIT / 2)
    assert part.pad_shape.difference(cuttable.buffer(0.01)).area < 0.01


def test_fr24_seated_parts_do_not_collide_with_the_cut_base():
    parts = [
        _part(L_SHAPE, (10, 10), "a"),
        _part(box(0, 0, 12, 12), (42, 12), "b"),
        _part(box(0, 0, 12, 12), (54.6, 12), "c"),
    ]
    seated = seat_parts(parts, SLOPE, BIT)
    base = cut_pockets(build_terrain_plate(GRID, 1.0, 1.0, 23.0), seated)
    assert base.is_watertight
    for part in seated:
        mesh = part_mesh(part)
        mesh.apply_translation([*part.position_on_base, part.seat_mm])
        assert mesh.intersection(base).volume < 0.01


def test_fr24_a_lower_pad_leaves_its_uphill_neighbor_standing():
    low, high = seat_parts(
        [_part(box(0, 0, 12, 12), (20, 20), "low"), _part(box(0, 0, 12, 12), (34, 20), "high")],
        SLOPE,
        BIT,
    )
    assert (low.seat_mm, high.seat_mm) == pytest.approx((25.0, 26.4))
    pad_edge = low.position_on_base[0] + low.pad_shape.bounds[2]
    assert placed_body(high).bounds[0] - pad_edge >= MIN_WALL_MM - 0.01


def test_fr24_neighbors_too_close_for_a_wall_share_the_lower_level():
    low, high = seat_parts(
        [_part(box(0, 0, 12, 12), (20, 20), "low"), _part(box(0, 0, 12, 12), (32.6, 20), "high")],
        SLOPE,
        BIT,
    )
    assert low.seat_mm == high.seat_mm == pytest.approx(25.0)
    # The roof stays where it was: 8 mm above its own natural ground at 26.26.
    assert high.seat_mm + high.height_mm == pytest.approx(26.26 + 8.0)


def test_fr24_no_slivers_of_hillside_between_pads():
    gap = 2 * apron_mm(BIT) + 0.4  # leaves 0.4 mm of ground between the two pads
    low, high = seat_parts(
        [
            _part(box(0, 0, 12, 12), (20, 20), "low"),
            _part(box(0, 0, 12, 12), (32 + gap, 20), "high"),
        ],
        SLOPE,
        BIT,
    )
    # The higher part's cut takes the strip between them down to its level.
    strip = box(32, 21, 32 + gap, 31)
    pads = [translate(p.pad_shape, *p.position_on_base) for p in (low, high)]
    assert unary_union(pads).buffer(0.01).contains(strip)
    assert (
        strip.difference(unary_union([pads[1], placed_body(low).buffer(apron_mm(BIT))])).area < 0.01
    )
