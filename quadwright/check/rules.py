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
from pathlib import Path
from typing import Literal

import manifold3d
import numpy as np
import trimesh
from shapely import STRtree
from shapely.affinity import translate
from shapely.geometry import MultiPolygon, Point
from shapely.geometry.base import BaseGeometry

from quadwright.model import FabSpec, Joint, Kit, Part

Severity = Literal["error", "warning"]

# PLACEHOLDER, not a measured limit -- Carson's call. Below this, the strip
# of base left standing between two pockets is reported as a warning.
THIN_WALL_MM = 1.0

# PLACEHOLDER: a pocket missing more than this share of its area once the
# round bit has cut it is reported as "can't be cut" rather than as a
# corner-fit problem.
MAX_UNREACHABLE_SHARE = 0.10

# 10 microns: ignore overlaps smaller than this. They come from drawing
# arcs as short straight segments, not from anything a mill would show.
_TOLERANCE_MM = 0.01
_ARC_SEGMENTS = 32


@dataclass(frozen=True)
class Finding:
    """One thing wrong with the kit. `part_id` is None when it's about the whole kit."""

    rule: str
    severity: Severity
    message: str
    part_id: str | None = None


def pocket_as_milled(shape: BaseGeometry, tool_radius_mm: float) -> BaseGeometry:
    """The part of a pocket outline a round bit can really clear.

    Shrinking by the bit's radius gives everywhere the bit's *center* can
    go; growing back by the same radius gives everything it then sweeps.
    Inside corners come out rounded, and any neck narrower than the bit
    disappears. (This shrink-then-grow is called a morphological opening.)
    """
    return shape.buffer(-tool_radius_mm).buffer(tool_radius_mm, quad_segs=_ARC_SEGMENTS)


def tenon_as_milled(shape: BaseGeometry, tool_radius_mm: float) -> BaseGeometry:
    """The tenon left standing after a round bit cuts around the outside of it.

    The mirror image of a pocket: here the bit is outside the shape, so
    the *notch* of an L-shaped tenon keeps a fillet of wood the bit can't
    get into, while outside corners come out sharp. (Grow-then-shrink: a
    morphological closing.)
    """
    return shape.buffer(tool_radius_mm, quad_segs=_ARC_SEGMENTS).buffer(
        -tool_radius_mm, quad_segs=_ARC_SEGMENTS
    )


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
    if not fab.pockets_cut:
        yield Finding("no-pockets", "error", "the base has no pockets, so no part can be seated")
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
    footprint = part.footprint_local.buffer(_TOLERANCE_MM)
    holes = [Point(p).buffer(fab.dowel_diameter_mm / 2) for p in joint.dowel_points]
    if not holes or not all(footprint.contains(hole) for hole in holes):
        yield Finding("joint-off-part", "error", "a dowel is not fully under the part", part.id)


def _check_tenon(part: Part, joint: Joint, fab: FabSpec) -> Iterator[Finding]:
    tenon = joint.tenon_shape
    footprint = part.footprint_local
    if tenon is None or tenon.is_empty:
        yield Finding("joint-off-part", "error", "the tenon shrank away to nothing", part.id)
        return
    if not footprint.buffer(_TOLERANCE_MM).contains(tenon):
        yield Finding("joint-off-part", "error", "the tenon sticks out past the part", part.id)

    radius_mm = fab.tool_diameter_mm / 2
    bit_centers = footprint.buffer(-radius_mm)
    if bit_centers.is_empty:
        yield Finding(
            "pocket-uncuttable", "error", "the bit doesn't fit anywhere in the pocket", part.id
        )
        return
    if isinstance(bit_centers, MultiPolygon):
        yield Finding(
            "pocket-uncuttable",
            "error",
            f"a neck narrower than the bit splits the pocket into {len(bit_centers.geoms)}",
            part.id,
        )
        return
    pocket = pocket_as_milled(footprint, radius_mm)
    unreachable = footprint.difference(pocket).area / footprint.area
    if unreachable > MAX_UNREACHABLE_SHARE:
        yield Finding(
            "pocket-uncuttable",
            "error",
            f"the bit can't reach {unreachable:.0%} of the pocket",
            part.id,
        )
        return

    # Only asked of pockets that can be cut: otherwise every uncuttable
    # pocket would be reported twice for the same cause.
    clash = tenon_as_milled(tenon, radius_mm).difference(pocket.buffer(_TOLERANCE_MM))
    if clash.area > 1e-6:
        yield Finding(
            "tenon-doesnt-fit",
            "error",
            "the bit's round corners leave wood where the tenon and pocket meet",
            part.id,
        )


_PART_RULES: tuple[Callable[[Part, FabSpec], Iterator[Finding]], ...] = (
    _check_setups,
    _check_joint,
)


def _check_placement(kit: Kit) -> Iterator[Finding]:
    """Where parts sit: inside the base outline, clear of each other."""
    outline = kit.base_plate.buffer(_TOLERANCE_MM)
    placed = [
        translate(p.footprint_local, xoff=p.position_on_base[0], yoff=p.position_on_base[1])
        for p in kit.parts
    ]
    for part, footprint in zip(kit.parts, placed, strict=True):
        if not outline.contains(footprint):
            yield Finding("off-base", "error", "the part hangs over the edge of the base", part.id)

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
            gap_mm = footprint.distance(placed[j])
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
    solid = manifold3d.Manifold(
        manifold3d.Mesh(
            vert_properties=np.asarray(mesh.vertices, dtype=np.float32),
            tri_verts=np.asarray(mesh.faces, dtype=np.uint32),
        )
    )
    return len(solid.decompose())
