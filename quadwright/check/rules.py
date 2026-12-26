"""Manufacturability rules for a finished kit (M15, FR-26).

"Every STL is watertight" says a mesh is a valid solid. It doesn't say a
mill can make it, or that the pieces go together. These rules ask that.

Everything is read from kit.json and the exported STLs, never re-derived
from OSM data, so the check judges what was really written to disk.

No rule assumes the base is a rectangle: parts are compared against
`kit.base_plate`, whatever outline that is, since each campus has its own
shape.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cache, reduce
from pathlib import Path
from typing import Literal

import manifold3d
import numpy as np
import trimesh
from shapely import STRtree
from shapely.affinity import translate
from shapely.geometry import Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from quadwright.joinery.cut import placed_pocket
from quadwright.joinery.milling import (
    MAX_TWIST_DEG,
    TOLERANCE_MM,
    can_twist,
    outside_as_milled,
    pocket_as_milled,
    tenon_fits,
)
from quadwright.joinery.seating import placed_body
from quadwright.model import FabSpec, Joint, Kit, Part

Severity = Literal["error", "warning"]

# PLACEHOLDER, not a measured limit -- Carson's call. Below this, the strip
# of base left standing between two pockets is reported as a warning.
THIN_WALL_MM = 1.0

# PLACEHOLDER: a tenon under less than this share of its part is reported
# as a warning, since the rest of the part only rests on the base.
MIN_SUPPORT_SHARE = 0.5

# Slices are taken this far above or below a surface, to be clearly on one side of it.
_SLICE_MM = 0.05

# Overlaps smaller than this are rounding in the STL file, not wood.
_SPECK_MM2 = 0.01


@dataclass(frozen=True)
class Finding:
    """One thing wrong with the kit. `part_id` is None when it's about the whole kit."""

    rule: str
    severity: Severity
    message: str
    part_id: str | None = None


def check_kit(kit: Kit, out_dir: str | Path) -> list[Finding]:
    """Run every rule. `out_dir` is the campus's outputs folder, holding the STLs."""
    if kit.fab is None:
        raise ValueError("kit has no fab settings, so there is no tool to check it against")

    findings = list(_check_whole_kit(kit, kit.fab))
    for part in kit.parts:
        for rule in _PART_RULES:
            findings.extend(rule(part, kit.fab))
    findings.extend(_check_placement(kit))
    findings.extend(_check_stls(kit, Path(out_dir)))
    return findings


def _check_whole_kit(kit: Kit, fab: FabSpec) -> Iterator[Finding]:
    if not kit.parts:
        yield Finding("no-parts", "error", "the kit has no parts")
    if fab.tool_type != "flat_end_mill":
        yield Finding(
            "tool-type",
            "error",
            f"pockets and tenons assume a flat end mill, but the config asks for {fab.tool_type}",
        )
    if fab.pocket_depth_mm >= fab.base_floor_mm:
        yield Finding(
            "pocket-depth",
            "error",
            f"{fab.pocket_depth_mm:g} mm pockets break through the {fab.base_floor_mm:g} mm base",
        )


def _check_setups(part: Part, fab: FabSpec) -> Iterator[Finding]:
    # A tenon (or pin) is narrower than the building standing on it, so
    # from above the building hides it: it can only be cut from below.
    faces: set[str] = {setup.face_up for setup in part.setups}
    if part.joint is not None and "bottom" not in faces:
        yield Finding(
            "no-bottom-setup",
            "error",
            "the joint is on the underside, but no setup faces the underside up",
            part.id,
        )


def _check_joint(part: Part, fab: FabSpec) -> Iterator[Finding]:
    if part.joint is None:
        yield Finding("no-joint", "error", "the part has no joint", part.id)
    elif part.joint.kind == "dowels":
        yield from _check_dowels(part, part.joint, fab)
    else:
        yield from _check_tenon(part, part.joint, fab)


def _check_dowels(part: Part, joint: Joint, fab: FabSpec) -> Iterator[Finding]:
    if fab.dowel_diameter_mm < fab.tool_diameter_mm:
        yield Finding(
            "dowel-hole",
            "error",
            f"{fab.dowel_diameter_mm:g} mm dowel holes are smaller than the "
            f"{fab.tool_diameter_mm:g} mm bit",
            part.id,
        )
    # Growing the footprint by the tolerance forgives float noise at its edge.
    footprint = part.footprint_local.buffer(TOLERANCE_MM)
    holes = [Point(p).buffer(fab.dowel_diameter_mm / 2) for p in joint.dowel_points]
    if not holes or not all(footprint.contains(hole) for hole in holes):
        yield Finding("joint-off-part", "error", "a dowel is not fully under the part", part.id)


def _check_tenon(part: Part, joint: Joint, fab: FabSpec) -> Iterator[Finding]:
    tenon, pocket = joint.tenon_shape, joint.pocket_shape
    body = part.footprint_local
    if tenon is None or tenon.is_empty or pocket is None or pocket.is_empty:
        yield Finding("joint-off-part", "error", "there is no tenon or no pocket", part.id)
        return
    if not body.buffer(TOLERANCE_MM).contains(unary_union([tenon, pocket])):
        yield Finding("joint-off-part", "error", "the joint sticks out past the part", part.id)

    radius_mm = fab.tool_diameter_mm / 2
    reachable = pocket_as_milled(pocket, radius_mm)
    if reachable.is_empty:
        yield Finding(
            "pocket-uncuttable", "error", "the bit doesn't fit anywhere in the pocket", part.id
        )
        return
    if not tenon_fits(pocket, tenon, radius_mm):
        yield Finding(
            "tenon-doesnt-fit",
            "error",
            "the bit's round corners leave wood where the tenon and pocket meet",
            part.id,
        )
        return

    support = tenon.area / body.area
    if support < MIN_SUPPORT_SHARE:
        yield Finding(
            "small-tenon", "warning", f"the tenon is under only {support:.0%} of the part", part.id
        )
    if can_twist(tenon, pocket, radius_mm):
        yield Finding(
            "can-twist",
            "warning",
            f"the part can turn {MAX_TWIST_DEG:g} degrees or more in its pocket",
            part.id,
        )


def _check_body(part: Part, fab: FabSpec) -> Iterator[Finding]:
    left_standing = outside_as_milled(part.footprint_local, fab.tool_diameter_mm / 2)
    if left_standing.difference(part.footprint_local.buffer(TOLERANCE_MM)).area > 1e-6:
        yield Finding(
            "body-uncuttable",
            "error",
            "the part has a notch or gap the bit can't get into, so it won't look as drawn",
            part.id,
        )


_PART_RULES: tuple[Callable[[Part, FabSpec], Iterator[Finding]], ...] = (
    _check_setups,
    _check_body,
    _check_joint,
)


def _check_placement(kit: Kit) -> Iterator[Finding]:
    """Where parts sit: inside the base outline, clear of each other."""
    outline = kit.base_plate.buffer(TOLERANCE_MM)
    placed = [placed_body(p) for p in kit.parts]
    for part, footprint in zip(kit.parts, placed, strict=True):
        if not outline.contains(footprint):
            yield Finding("off-base", "error", "the part hangs over the edge of the base", part.id)

    pockets = [placed_pocket(p) for p in kit.parts]
    # The tree narrows each part's neighbors to the few nearby, instead of
    # measuring every pair on campus.
    tree = STRtree(placed)
    for i, footprint in enumerate(placed):
        for j in sorted(int(n) for n in tree.query(footprint.buffer(THIN_WALL_MM))):
            if j <= i:
                continue  # itself, or a pair already reported from the other side
            other = kit.parts[j].id
            if footprint.intersection(placed[j]).area > 1e-6:
                yield Finding("overlap", "error", f"overlaps {other}", kit.parts[i].id)
                continue
            # Between the pockets, not the buildings: the pockets are what thin the base.
            gap_mm = pockets[i].distance(pockets[j])
            if gap_mm < THIN_WALL_MM:
                yield Finding(
                    "thin-wall",
                    "warning",
                    f"only {gap_mm:.2f} mm of base between this pocket and {other}'s",
                    kit.parts[i].id,
                )


def _check_stls(kit: Kit, out_dir: Path) -> Iterator[Finding]:
    """The files on disk. Skips any the config didn't ask `build` to write."""
    if "part_stl" in kit.outputs:
        found = {path.stem: path for path in sorted((out_dir / "parts").glob("*.stl"))}
        for part in kit.parts:
            path = found.pop(part.id, None)
            if path is None:
                yield Finding("stl-missing", "error", "no STL was written", part.id)
            else:
                yield from _check_solid(trimesh.load_mesh(path), part.id)
        # Whatever is left matches no part: an earlier, larger build wrote it.
        for name in found:
            yield Finding(
                "stl-leftover", "error", f"parts/{name}.stl is left over from an earlier build"
            )

    if "base_stl" in kit.outputs:
        path = out_dir / "base.stl"
        if not path.exists():
            yield Finding("stl-missing", "error", "no base.stl was written")
            return
        base = trimesh.load_mesh(path)
        yield from _check_solid(base, None)
        if base.is_watertight and kit.fab is not None:
            yield from _check_seating(kit, kit.fab, base)
        min_x, min_y, max_x, max_y = kit.base_plate.bounds
        short_mm = max(
            base.bounds[0][0] - min_x,
            base.bounds[0][1] - min_y,
            max_x - base.bounds[1][0],
            max_y - base.bounds[1][1],
        )
        if short_mm > 0.1:
            yield Finding(
                "base-too-small",
                "error",
                f"base.stl stops {short_mm:.1f} mm short of the outline in kit.json",
            )


def _check_seating(kit: Kit, fab: FabSpec, base: trimesh.Trimesh) -> Iterator[Finding]:
    """Does each part really go into the base that was exported? (FR-24)

    Works from horizontal slices of base.stl rather than from the pads in
    kit.json, so a mistake in making the pads can't hide itself here. The
    ground never overhangs, so wood that is in the way at any height is in
    the slice just above the part's underside too.
    """
    solid = _as_manifold(base)
    radius_mm = fab.tool_diameter_mm / 2

    @cache  # on a flat base every part asks for the same few slices
    def wood_at(z_mm: float) -> BaseGeometry:
        rings = [Polygon(ring) for ring in solid.slice(z_mm).to_polygons()]
        # Outer edges and holes come back alike; overlapping them cancels out the holes.
        return reduce(lambda a, b: a.symmetric_difference(b), rings, Polygon())

    for part in kit.parts:
        body = placed_body(part)
        joint = _placed_joint(part, fab)
        # Only the surroundings matter, and slices of a whole campus are big.
        window = body.envelope.buffer(6 * radius_mm)
        above = wood_at(round(part.seat_mm + _SLICE_MM, 3)).intersection(window)
        cleared = pocket_as_milled(window.difference(above), radius_mm).buffer(TOLERANCE_MM)
        if body.difference(cleared).area > _SPECK_MM2:
            yield Finding(
                "part-blocked", "error", "the ground beside the part is in its way", part.id
            )
        if joint is not None:
            low = wood_at(round(part.seat_mm - fab.pocket_depth_mm + _SLICE_MM, 3))
            if joint.intersection(low).area > _SPECK_MM2:
                yield Finding(
                    "joint-blocked", "error", "the base has no pocket where the joint goes", part.id
                )
        below = wood_at(round(part.seat_mm - _SLICE_MM, 3)).buffer(TOLERANCE_MM)
        if body.difference(unary_union([below, placed_pocket(part)])).area > _SPECK_MM2:
            yield Finding("unsupported", "error", "part of the building hangs over a gap", part.id)

        rim = body.buffer(radius_mm + 0.5)  # just past the pad's edge
        if rim.intersects(wood_at(round(part.seat_mm + part.height_mm, 3))):
            yield Finding(
                "buried", "warning", "the ground beside the part is higher than its roof", part.id
            )


def _placed_joint(part: Part, fab: FabSpec) -> BaseGeometry | None:
    """The outline of what goes down into the base: the tenon, or the dowel pins."""
    joint = part.joint
    if joint is None:
        return None
    shape = joint.tenon_shape
    if joint.kind == "dowels":
        pin_mm = fab.dowel_diameter_mm / 2 - joint.clearance_mm
        shape = unary_union([Point(p).buffer(pin_mm) for p in joint.dowel_points])
    if shape is None:
        return None
    return translate(shape, xoff=part.position_on_base[0], yoff=part.position_on_base[1])


def _check_solid(mesh: trimesh.Trimesh, part_id: str | None) -> Iterator[Finding]:
    name = part_id or "base"
    if not mesh.is_watertight:
        yield Finding("stl-not-solid", "error", f"{name}.stl is not watertight", part_id)
        return
    bodies = _count_bodies(mesh)
    if bodies != 1:
        yield Finding("stl-not-solid", "error", f"{name}.stl is {bodies} separate bodies", part_id)


def _count_bodies(mesh: trimesh.Trimesh) -> int:
    """How many disconnected solids are in the mesh.

    trimesh has `body_count`, but it needs scipy, which isn't a
    dependency here. manifold3d (already used for booleans) does it too.
    """
    return len(_as_manifold(mesh).decompose())


def _as_manifold(mesh: trimesh.Trimesh) -> manifold3d.Manifold:
    return manifold3d.Manifold(
        manifold3d.Mesh(
            vert_properties=np.asarray(mesh.vertices, dtype=np.float32),
            tri_verts=np.asarray(mesh.faces, dtype=np.uint32),
        )
    )
