"""What a round bit really leaves behind, and joint outlines that allow for it (FR-25, ADR-0008).

A spinning bit is a circle, so it can't cut a sharp *inside* corner: it
leaves a fillet of its own radius. Pockets and tenons have that problem
at opposite corners:

- a pocket is cut from the inside, so its ordinary corners come out round
- a tenon is cut from the outside, so the *notch* of an L comes out round

A square tenon therefore jams in the corners of its own pocket. Rounding
one shared outline at both kinds of corner, before making either piece,
lets both be cut exactly as drawn.
"""

from __future__ import annotations

from shapely.affinity import rotate
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry

# 10 microns: overlaps smaller than this come from drawing arcs as short
# straight segments, not from anything a mill would show.
TOLERANCE_MM = 0.01

# PLACEHOLDER: a part that can turn this far in its pocket counts as loose.
# ADR-0004 wants parts that can't rotate, but a small tenon rounded for the
# bit is nearly a circle.
MAX_TWIST_DEG = 5.0

# Outlines are rounded to slightly more than the bit's radius, so that the
# segments standing in for each arc never dip under it.
RADIUS_MARGIN_MM = 0.02
_ARC_SEGMENTS = 16  # per quarter circle


def pocket_as_milled(shape: BaseGeometry, tool_radius_mm: float) -> BaseGeometry:
    """The part of a pocket outline a round bit can really clear.

    Shrinking by the bit's radius gives everywhere the bit's *center* can
    go; growing back by the same radius gives everything it then sweeps.
    Inside corners come out rounded, and any neck narrower than the bit
    disappears. (This shrink-then-grow is called a morphological opening.)
    """
    return shape.buffer(-tool_radius_mm).buffer(tool_radius_mm, quad_segs=_ARC_SEGMENTS)


def outside_as_milled(shape: BaseGeometry, tool_radius_mm: float) -> BaseGeometry:
    """The solid left standing after a round bit cuts around the outside of it.

    The mirror image of a pocket: notches keep a fillet of wood the bit
    can't get into, and gaps narrower than the bit stay filled, while
    outside corners come out sharp. (Grow-then-shrink: a closing.)
    """
    return shape.buffer(tool_radius_mm, quad_segs=_ARC_SEGMENTS).buffer(
        -tool_radius_mm, quad_segs=_ARC_SEGMENTS
    )


def tenon_fits(pocket: BaseGeometry, tenon: BaseGeometry, tool_radius_mm: float) -> bool:
    """True when the tenon goes into the pocket, once both are cut with this bit."""
    cut_pocket = pocket_as_milled(pocket, tool_radius_mm).buffer(TOLERANCE_MM)
    return outside_as_milled(tenon, tool_radius_mm).difference(cut_pocket).area < 1e-6


def can_twist(
    tenon: BaseGeometry, pocket: BaseGeometry, tool_radius_mm: float, degrees: float = MAX_TWIST_DEG
) -> bool:
    """True when the seated tenon can turn this far, either way, before it jams."""
    cut_pocket = pocket_as_milled(pocket, tool_radius_mm).buffer(TOLERANCE_MM)
    return any(
        cut_pocket.contains(rotate(tenon, angle, origin=tenon.centroid))
        for angle in (degrees, -degrees)
    )


def body_outline(footprint_mm: Polygon | MultiPolygon, tool_diameter_mm: float) -> Polygon:
    """A part's outline as the bit will leave it: same walls, notches rounded.

    Used as the part's real footprint, so the STL shows what comes off the
    mill. Outside corners stay sharp.
    """
    outline = outside_as_milled(footprint_mm, tool_diameter_mm / 2 + RADIUS_MARGIN_MM)
    if isinstance(outline, MultiPolygon):  # the round trip can shed a speck of area
        outline = max(outline.geoms, key=lambda piece: piece.area)
    assert isinstance(outline, Polygon)
    return outline


def has_room_for_bit(body_mm: BaseGeometry, tool_diameter_mm: float) -> bool:
    """True when a pocket under this part could be cut at all."""
    return not body_mm.buffer(-tool_diameter_mm / 2 - RADIUS_MARGIN_MM).is_empty


def joint_outline(
    body_mm: Polygon, clearance_mm: float, tool_diameter_mm: float
) -> Polygon | MultiPolygon:
    """The rounded outline a part's pocket and tenon share, within the part's `body_outline`.

    Wings too thin for the bit get no pocket under them; they simply rest
    on the base. That can split the outline into several pegs, which is
    fine in one part -- unless two pegs are so close that the bit can't
    pass between them, leaving wood that the pocket has no room for. The
    same goes for two that overlap at a waist narrower than the bit: they
    meet in sharp notches the bit can't cut into the tenon. Then
    try the largest peg alone, and then rounder outlines, which move
    pegs apart, and keep the biggest that fits. If nothing does, return the
    last attempt and let `quadwright check` report it.
    """
    outline: Polygon | MultiPolygon = Polygon()
    fitting: list[Polygon | MultiPolygon] = []
    radius_mm = tool_diameter_mm / 2
    for factor in (1.0, 1.25, 1.5):
        rounding_mm = factor * (radius_mm + RADIUS_MARGIN_MM)
        rounded = pocket_as_milled(body_mm, rounding_mm)
        if not isinstance(rounded, Polygon | MultiPolygon) or rounded.is_empty:
            break  # too narrow for this much rounding
        candidates: list[Polygon | MultiPolygon] = [rounded]
        # Everywhere the bit's center can go. More than one piece means it can't
        # travel between them, even if the pockets it cuts from each overlap.
        reach = body_mm.buffer(-rounding_mm)
        if isinstance(reach, MultiPolygon):
            pegs = [piece.buffer(rounding_mm, quad_segs=_ARC_SEGMENTS) for piece in reach.geoms]
            candidates.append(max(pegs, key=lambda peg: peg.area))
        for outline in candidates:
            if tenon_fits(outline, outline.buffer(-clearance_mm), radius_mm):
                fitting.append(outline)
    return max(fitting, key=lambda fit: fit.area) if fitting else outline
