"""Pick a few real parts from a built kit for a first trial cut (FR-34).

The tolerance coupon (quadwright.fab.coupon) finds one number, the
clearance, using plain square pegs. This finds out whether the *kit* works:
a handful of its own parts, chosen because each could go wrong in a
different way, on a small flat base. The result is an ordinary Kit, so it
is exported and checked exactly like the full one.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import combinations

from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from quadwright.joinery.cut import placed_pocket
from quadwright.joinery.milling import can_twist
from quadwright.model import Kit, Part

# Layout choices for a cheap little board, not fit values.
MAX_PART_SIDE_MM = 45.0
ROW_WIDTH_MM = 120.0
MARGIN_MM = 12.0


@dataclass(frozen=True)
class TestPiece:
    """A small Kit, plus what each of its parts is there to find out."""

    __test__ = False  # the name starts with "Test", so pytest would try to run it

    kit: Kit
    questions: dict[str, str]  # part id -> what to look for


def build_test_piece(kit: Kit) -> TestPiece:
    """Choose the parts and lay them out on their own base. Part ids match the full kit."""
    if kit.fab is None:
        raise ValueError("kit has no fab settings, so there is no bit to plan a test for")
    groups = _choose(kit, kit.fab.tool_diameter_mm / 2)
    placed, width_mm, depth_mm = _lay_out([parts for parts, _ in groups], kit.fab.base_floor_mm)
    questions = {p.id: question for parts, question in groups for p in parts}
    return TestPiece(
        kit=Kit(
            campus=f"{kit.campus}-testpiece",
            base_plate=box(0, 0, width_mm, depth_mm),
            parts=placed,
            report={"questions": questions},
            fab=kit.fab,
            outputs=("part_stl", "base_stl"),
        ),
        questions=questions,
    )


def _choose(kit: Kit, tool_radius_mm: float) -> list[tuple[list[Part], str]]:
    """Up to five parts: the riskiest of each kind, never the same part twice."""
    left = [
        p
        for p in kit.parts
        if p.joint is not None
        and p.joint.kind == "tenon"
        and max(_size(p.footprint_local)) <= MAX_PART_SIDE_MM
    ]
    if not left:
        raise ValueError(f"no part with a tenon is under {MAX_PART_SIDE_MM:g} mm long")
    groups: list[tuple[list[Part], str]] = []

    def take(parts: list[Part], question: str) -> None:
        groups.append((parts, question))
        for part in parts:
            left.remove(part)

    if len(left) >= 2:
        pair = min(combinations(left, 2), key=lambda ab: _wall_mm(*ab))
        # Any pair has *some* distance; only a near neighbor makes a wall worth testing.
        if _wall_mm(*pair) <= 2 * tool_radius_mm:
            take(
                list(pair),
                f"The {_wall_mm(*pair):.2f} mm strip of base between these two pockets: "
                "does it survive cutting and fitting?",
            )

    def take_best(score: Callable[[Part], float], question: str) -> None:
        if left:
            take([max(left, key=score)], question)

    twisty = [
        p
        for p in left
        if can_twist(p.joint.tenon_shape, p.joint.pocket_shape, tool_radius_mm)  # type: ignore[union-attr]
    ]
    if twisty:
        smallest = min(twisty, key=lambda p: p.footprint_local.area)
        take([smallest], "A tiny, nearly round tenon: how far does it turn once seated?")

    take_best(
        lambda p: 1 - p.footprint_local.area / p.footprint_local.convex_hull.area,
        "The most notched outline: does it seat fully, with no gap in the notches?",
    )
    take_best(
        # Height over the tenon's rough width: how easily it could tip out.
        lambda p: p.height_mm / p.joint.tenon_shape.area**0.5,  # type: ignore[union-attr]
        f"The tallest for its tenon: does a {kit.fab.pocket_depth_mm:g} mm tenon hold it "  # type: ignore[union-attr]
        "when the base is tilted or shaken?",
    )
    return groups


def _wall_mm(a: Part, b: Part) -> float:
    return placed_pocket(a).distance(placed_pocket(b))


def _size(shape: BaseGeometry) -> tuple[float, float]:
    min_x, min_y, max_x, max_y = shape.bounds
    return max_x - min_x, max_y - min_y


def _lay_out(groups: list[list[Part]], base_top_mm: float) -> tuple[list[Part], float, float]:
    """Set groups out in rows. Parts within a group keep their real spacing.

    Returns the moved parts and the board's width and depth.
    """
    placed: list[Part] = []
    x = y = MARGIN_MM
    row_depth = board_width = 0.0
    for group in groups:
        lows = [p.position_on_base for p in group]
        low_x, low_y = min(at[0] for at in lows), min(at[1] for at in lows)
        sizes = [_size(p.footprint_local) for p in group]
        width = max(at[0] - low_x + s[0] for at, s in zip(lows, sizes, strict=True))
        depth = max(at[1] - low_y + s[1] for at, s in zip(lows, sizes, strict=True))
        if x > MARGIN_MM and x + width > ROW_WIDTH_MM:  # start a new row
            x, y, row_depth = MARGIN_MM, y + row_depth + MARGIN_MM, 0.0
        placed += [
            replace(
                p,
                position_on_base=(at[0] - low_x + x, at[1] - low_y + y),
                # The board is flat, even if the kit's own base is terrain.
                seat_mm=base_top_mm,
                pad_shape=None,
            )
            for p, at in zip(group, lows, strict=True)
        ]
        x += width + MARGIN_MM
        row_depth = max(row_depth, depth)
        board_width = max(board_width, x)
    return placed, board_width, y + row_depth + MARGIN_MM


def build_cut_sheet(piece: TestPiece, base_species: str) -> str:
    """Instructions for whoever cuts it, then a form to fill in afterwards."""
    kit, fab = piece.kit, piece.kit.fab
    assert fab is not None
    _, _, width, depth = kit.base_plate.bounds
    lines = [
        f"Test piece: {kit.campus}",
        "",
        "All files are STL in millimeters, at final size (no scaling).",
        f"Bit: {fab.tool_diameter_mm:g} mm {fab.tool_type.replace('_', ' ')}. Every inside corner",
        "is drawn with room for this bit. A wider one can't cut these files.",
        "",
        "CUT",
        f"  base.stl: {base_species}, {width:.0f} x {depth:.0f} x {fab.base_floor_mm:g} mm, with "
        f"{fab.pocket_depth_mm:g} mm deep pockets in the top.",
    ]
    for part in kit.parts:
        width, depth = _size(part.footprint_local)
        lines.append(
            f"  parts/{part.id}.stl: {part.species}, {width:.1f} x {depth:.1f} x "
            f"{part.height_mm + fab.pocket_depth_mm:.1f} mm including the tenon"
        )
    lines += [
        "  coupon/pockets.stl and coupon/tenons.stl: the same wood as the parts.",
        "",
        "  Parts need two sides cut: the building from above, and the tenon from",
        "  below. How to hold and flip them is up to whoever runs the machine.",
        "  Number the pieces in pencil BEFORE cutting them free. The coupon's five",
        "  tenons differ by hundredths of a millimeter and look identical.",
        "  Don't sand or trim anything until it has been tested as cut.",
        "",
        "TEST AND WRITE DOWN",
        "  1. Coupon: which tenon (1-5, see coupon/manifest.txt) is snug but still",
        "     comes out by hand?                                    ____",
        "  2. Parts (these were cut with the clearance shown):",
    ]
    for part in kit.parts:
        clearance = part.joint.clearance_mm if part.joint is not None else 0.0
        lines += [
            f"     {part.id} ({clearance:g} mm): {piece.questions[part.id]}",
            "       seats fully? ____  tight / right / loose? ____  answer: ____________",
        ]
    lines += [
        "  3. Anything that broke, burned, or couldn't be cut?      ____________",
        "",
        "Afterwards, put the coupon's answer in configs/species/<wood>.yaml",
        "(clearance_mm and tested_on). The coupon's tenons are 10 mm deep and the",
        f"kit's are {fab.pocket_depth_mm:g} mm, so if the two disagree, trust the parts.",
    ]
    return "\n".join(lines) + "\n"
