"""Give every part a flat place to stand on sloping ground (M17, FR-24, ADR-0009).

A part has a flat underside, and hills don't. So the base is first cut
flat under each part -- a landing pad, level with the lowest ground the
part covers -- and the joint's pocket is then cut into that pad, exactly
as it is on a flat base. Uphill, the building ends up set into the slope,
as real ones are.

Two things make this more than "cut the footprint flat":

- The bit is round and has to get all the way around the building, so
  the pad is wider than the building (the *apron*).
- On a slope the lower building's pad is deeper, and could dig away the
  ground its uphill neighbor stands on. The pad is kept clear of that
  ground. Where the two are too close for the bit to do so, the uphill
  part steps down to share its neighbor's level.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from shapely import STRtree
from shapely.affinity import translate
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from quadwright.joinery.milling import RADIUS_MARGIN_MM, outside_as_milled, pocket_as_milled
from quadwright.mesh.terrain import GroundSurface
from quadwright.model import Part

# PLACEHOLDER, the same guess as the check's thin-wall warning: ground
# thinner than this is not left standing beside a pad.
MIN_WALL_MM = 1.0

# Heights closer than this count as level (1 micron).
_LEVEL_MM = 0.001


def apron_mm(tool_diameter_mm: float) -> float:
    """How far a pad reaches past its building: one bit radius.

    That is the least that always works. Growing any outline by the bit's
    radius gives a shape the bit can cut completely, however sharp the
    building's corners are.
    """
    return tool_diameter_mm / 2 + RADIUS_MARGIN_MM


def seat_parts(parts: Sequence[Part], ground: GroundSurface, tool_diameter_mm: float) -> list[Part]:
    """Set each part's `seat_mm` and `pad_shape`.

    A part that has to step down gets that much taller, so its roof stays
    at the right elevation and only the buried end of the block changes.
    """
    bodies = [placed_body(part) for part in parts]
    natural = [ground.min_height_under(body, (0.0, 0.0)) for body in bodies]
    seats = list(natural)
    pads = _pads(parts, bodies, seats, tool_diameter_mm)

    seated = []
    for part, body, pad, seat, before in zip(parts, bodies, pads, seats, natural, strict=True):
        x, y = part.position_on_base
        # On level ground there is nothing to cut away, so no pad.
        needs_pad = ground.max_height_under(unary_union([pad, body]), (0.0, 0.0)) > seat + _LEVEL_MM
        seated.append(
            replace(
                part,
                seat_mm=seat,
                pad_shape=translate(pad, xoff=-x, yoff=-y) if needs_pad else None,
                height_mm=part.height_mm + (before - seat),
            )
        )
    return seated


def placed_body(part: Part) -> BaseGeometry:
    """The part's outline where it stands on the base, in campus mm."""
    x, y = part.position_on_base
    return translate(part.footprint_local, xoff=x, yoff=y)


def _pads(
    parts: Sequence[Part],
    bodies: list[BaseGeometry],
    seats: list[float],
    tool_diameter_mm: float,
) -> list[BaseGeometry]:
    """Every part's pad, lowering entries of `seats` where neighbors must share a level."""
    if not bodies:
        return []
    apron = apron_mm(tool_diameter_mm)
    radius_mm = tool_diameter_mm / 2
    tree = STRtree(bodies)
    # Far enough to meet every part a pad (or the thin wall beside it) could touch.
    reach_mm = 2 * (apron + MIN_WALL_MM)
    near = [
        [int(j) for j in tree.query(body, predicate="dwithin", distance=reach_mm) if int(j) != i]
        for i, body in enumerate(bodies)
    ]

    def higher(i: int) -> list[int]:
        return [j for j in near[i] if seats[j] > seats[i] + _LEVEL_MM]

    def ground_to_keep(i: int) -> BaseGeometry:
        """What the uphill neighbors stand on, plus a wall to hold it up."""
        return unary_union([bodies[j].buffer(MIN_WALL_MM) for j in higher(i)] or [Polygon()])

    pads: list[BaseGeometry] = [Polygon()] * len(bodies)
    # Lowest first. Settling a part can only lower ones above it, never
    # below, so each part's level is final by the time its turn comes.
    waiting = set(range(len(bodies)))
    while waiting:
        i = min(waiting, key=lambda k: (seats[k], k))
        joint = parts[i].joint
        room_mm = joint.clearance_mm if joint is not None else 0.0
        while True:
            pad = pocket_as_milled(bodies[i].buffer(apron).difference(ground_to_keep(i)), radius_mm)
            uphill = higher(i)
            if not uphill or pad.contains(bodies[i].buffer(room_mm)):
                break
            closest = min(uphill, key=lambda j: bodies[i].distance(bodies[j]))
            seats[closest] = seats[i]
        pads[i] = pad
        waiting.remove(i)

    # Two pads almost touching would leave a sliver of hillside standing
    # between them. Shave such slivers off, down to the higher pad.
    # (Closing by half the wall fills exactly the gaps narrower than it.)
    widened = []
    for i, pad in enumerate(pads):
        level_or_lower = [pads[j] for j in near[i] if seats[j] <= seats[i] + _LEVEL_MM]
        joined = outside_as_milled(unary_union([pad, *level_or_lower]), MIN_WALL_MM / 2)
        slivers = joined.intersection(pad.buffer(MIN_WALL_MM)).difference(ground_to_keep(i))
        widened.append(unary_union([pad, slivers]))
    return widened
