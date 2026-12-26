"""Pick a district's buildings and draw a base around them (FR-28, ADR-0007).

Every campus has its own shape, so a district base isn't a rectangle cut
out of the map -- that slices through whatever building crosses its edge.
The config only says roughly *where* (`campus.focus.bbox`); the buildings
found there decide the outline. Every building is in the kit whole or not
at all, never sliced.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from shapely.affinity import scale as scale_shape
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from quadwright.config import Scale, Tiers
from quadwright.joinery.milling import body_outline
from quadwright.mesh.scale import compute_scale_mm_per_m, to_model_mm
from quadwright.model import Building
from quadwright.parts.merge import group_footprint, group_nearby_buildings, narrower_than_tool

# PLACEHOLDER, a look rather than a measurement: how far the outline
# reaches across open ground to join buildings up. Gaps up to about twice
# this get filled with base. It's also the radius of the outline's inward
# curves, so any bit up to 40 mm across can cut them.
OUTLINE_REACH_MM = 20.0

# How much of a district may be dropped for being out on its own, before the
# base stretches to reach it instead. One building always may.
MAX_STRANDED_SHARE = 0.1


@dataclass(frozen=True)
class District:
    """What a district kit is made from: buildings and outline in local UTM meters."""

    buildings: list[Building]
    outline_m: Polygon
    scale_mm_per_m: float
    left_out: list[Building]  # wanted, but too far from the rest to share a base (or too small)
    neighbors: list[Building]  # not in the kit, though the base covers part of their site


def outline_around(
    footprints_mm: Iterable[BaseGeometry], rim_mm: float, reach_mm: float = OUTLINE_REACH_MM
) -> Polygon | MultiPolygon:
    """A smooth outline at least `rim_mm` outside every footprint, courtyards filled in.

    Growing by rim + reach merges neighbors into one blob; shrinking back
    by just the reach leaves the rim, but keeps the ground between them
    filled. Buildings too far apart to merge give a MultiPolygon.
    """
    grown = unary_union([f.buffer(rim_mm + reach_mm) for f in footprints_mm])
    outline = grown.buffer(-reach_mm)
    pieces = outline.geoms if isinstance(outline, MultiPolygon) else [outline]
    # A union again, in case one filled-in piece now covers another.
    filled = unary_union([Polygon(piece.exterior) for piece in pieces])
    assert isinstance(filled, Polygon | MultiPolygon)  # polygons in, polygons out
    return filled


def select_district(
    buildings: list[Building],
    focus_area_m: Polygon,
    scale: Scale,
    rim_mm: float,
    tool_diameter_mm: float,
    tiers: Tiers,
) -> District:
    """Start from the buildings centered in `focus_area_m` and settle on a set and outline.

    The set, the scale and the outline all depend on each other: adding a
    building makes the district bigger, which shrinks the scale that fits
    `target_size_mm`, which moves the outline. So repeat until nothing
    changes:

    - any building centered inside the outline joins the kit, so there are
      no unexplained gaps in the middle
    - any chosen building left outside it (out on its own, or too small to mill
      and so given no base) is left out for good

    A left-out building can't come back, and otherwise the set only grows,
    so this always ends.

    Buildings the outline merely clips stay out, and are returned as
    `neighbors` to be reported. Taking those in too chains across a dense
    campus: each one pushes the outline into the next. On uw-madison that
    turned 121 buildings at 1:2700 into 277 at 1:5700.
    """
    chosen = {b.osm_id for b in buildings if focus_area_m.contains(b.footprint.centroid)}
    left_out: set[str] = set()
    may_strand = max(1, int(MAX_STRANDED_SHARE * len(chosen)))

    while True:
        district = [b for b in buildings if b.osm_id in chosen]
        if not district:
            raise ValueError("no buildings to put on the base in campus.focus.bbox")
        min_x, min_y, max_x, max_y = unary_union([b.footprint for b in district]).bounds
        scale_mm_per_m = _fit_scale(scale, max_x - min_x, max_y - min_y, rim_mm)

        origin_m = (min_x, min_y)
        footprints_mm = {
            b.osm_id: to_model_mm(b.footprint, origin_m, scale_mm_per_m) for b in buildings
        }
        outline, stranded = _outline_of_millable(
            district, footprints_mm, rim_mm, tool_diameter_mm, tiers, may_strand
        )
        # An allowance for the whole search, not for each round of it.
        may_strand -= stranded

        on_base = {i for i, f in footprints_mm.items() if outline.intersects(f)}
        kept = chosen & on_base
        joining = {i for i in on_base - chosen if outline.contains(footprints_mm[i].centroid)}
        settled = (kept | joining) - left_out
        if settled == chosen:
            return District(
                buildings=district,
                outline_m=_to_meters(outline, origin_m, scale_mm_per_m),
                scale_mm_per_m=scale_mm_per_m,
                left_out=[b for b in buildings if b.osm_id in left_out],
                neighbors=[b for b in buildings if b.osm_id in on_base - chosen - left_out],
            )
        left_out |= chosen - on_base
        chosen = settled


def _fit_scale(scale: Scale, width_m: float, height_m: float, rim_mm: float) -> float:
    """Like compute_scale_mm_per_m, but leaving room for the rim inside target_size_mm."""
    if scale.target_size_mm is not None:
        width_mm, height_mm = scale.target_size_mm
        scale = Scale(target_size_mm=(width_mm - 2 * rim_mm, height_mm - 2 * rim_mm))
    return compute_scale_mm_per_m(scale, width_m, height_m)


def _outline_of_millable(
    district: list[Building],
    footprints_mm: dict[str, Polygon],
    rim_mm: float,
    tool_diameter_mm: float,
    tiers: Tiers,
    may_strand: int,
) -> tuple[Polygon, int]:
    """The outline around the parts build_parts will keep, and how many of them it leaves out.

    Buildings too narrow to mill don't get a say, or the base would grow a
    bump around a shed that isn't in the kit.

    One or two buildings out on their own are dropped rather than stretching
    the base out to them. But where a district is spread out, dropping
    everything past a gap feeds on itself: fewer buildings means a larger
    scale, which widens the gaps, which drops more, down to a single
    building. So past `may_strand` parts, the outline reaches further instead.
    """
    groups = group_nearby_buildings(district, footprints_mm, tiers.merge_gap_mm)
    parts = [
        body_outline(group_footprint(g, footprints_mm, tiers.merge_gap_mm), tool_diameter_mm)
        for g in groups
    ]
    millable = [p for p in parts if not narrower_than_tool(p, tool_diameter_mm)]
    if not millable:
        raise ValueError("every building in campus.focus.bbox is narrower than the tool")
    reach_mm = OUTLINE_REACH_MM
    while True:  # ends, since a long enough reach joins everything
        outline = outline_around(millable, rim_mm, reach_mm)
        pieces = outline.geoms if isinstance(outline, MultiPolygon) else [outline]
        main = max(pieces, key=lambda piece: piece.area)
        stranded = sum(not main.intersects(part) for part in millable)
        if stranded <= may_strand:
            return main, stranded
        reach_mm *= 1.25


def _to_meters(
    outline_mm: Polygon, origin_m: tuple[float, float], scale_mm_per_m: float
) -> Polygon:
    """The reverse of to_model_mm."""
    factor = 1 / scale_mm_per_m
    in_meters = scale_shape(outline_mm, xfact=factor, yfact=factor, origin=(0, 0))
    # to_model_mm with a scale of 1 is just a shift by -origin; negate it to undo one.
    return to_model_mm(in_meters, (-origin_m[0], -origin_m[1]), 1.0)
