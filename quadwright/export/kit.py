"""Read and write kit.json, the contract between geometry and later stages (FR-13, FR-26).

CLAUDE.md: "kit.json is the contract between geometry code and exporters."
Downstream stages are meant to read this with `load_kit` instead of
re-deriving Parts from scratch; `quadwright check` is the first to do so.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from shapely.geometry import mapping, shape

from quadwright.model import FabSpec, Joint, Kit, Part, Setup, Tier

# Raise this whenever a change here would make an older kit.json unreadable
# or misleading. Files from before versions existed have no such key.
# 2: joints carry pocket_shape, since it is no longer the part's footprint.
# 3: parts carry seat_mm and pad_shape, for sloping ground.
SCHEMA_VERSION = 3


class KitVersionError(ValueError):
    """Raised when a kit.json was written by a different version of the format."""


def write_kit(kit: Kit, path: str | Path) -> Path:
    """Write a Kit to JSON at `path`, creating parent directories as needed."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_kit_to_dict(kit), indent=2), encoding="utf-8")
    return path


def load_kit(path: str | Path) -> Kit:
    """Read a kit.json back into the same Kit that `write_kit` was given."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    version = data.get("schema_version")
    if version != SCHEMA_VERSION:
        raise KitVersionError(
            f"{path} has kit format {version}, but this version of quadwright reads "
            f"{SCHEMA_VERSION}. Run `quadwright build` again."
        )
    return Kit(
        campus=data["campus"],
        base_plate=shape(data["base_plate"]),
        parts=[_part_from_dict(p) for p in data["parts"]],
        report=data["report"],
        fab=FabSpec(**data["fab"]) if data["fab"] is not None else None,
        outputs=tuple(data["outputs"]),
    )


def _part_from_dict(data: dict[str, Any]) -> Part:
    # Start from the raw fields, then rebuild the ones JSON can't hold as-is
    # (shapes, the Tier enum, and tuples, which JSON turns into lists).
    return Part(
        **{
            **data,
            "building_ids": tuple(data["building_ids"]),
            "footprint_local": shape(data["footprint_local"]),
            "tier": Tier[data["tier"]],
            "position_on_base": tuple(data["position_on_base"]),
            "pad_shape": shape(data["pad_shape"]) if data["pad_shape"] is not None else None,
            "joint": _joint_from_dict(data["joint"]) if data["joint"] is not None else None,
            "setups": tuple(Setup(**s) for s in data["setups"]),
        }
    )


def _joint_from_dict(data: dict[str, Any]) -> Joint:
    tenon, pocket = data["tenon_shape"], data["pocket_shape"]
    return Joint(
        kind=data["kind"],
        clearance_mm=data["clearance_mm"],
        tenon_shape=shape(tenon) if tenon is not None else None,
        pocket_shape=shape(pocket) if pocket is not None else None,
        dowel_points=tuple((x, y) for x, y in data["dowel_points"]),
    )


def _kit_to_dict(kit: Kit) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "campus": kit.campus,
        "base_plate": mapping(kit.base_plate),
        "parts": [_part_to_dict(p) for p in kit.parts],
        "report": kit.report,
        "fab": asdict(kit.fab) if kit.fab is not None else None,
        "outputs": list(kit.outputs),
    }


def _part_to_dict(part: Part) -> dict[str, Any]:
    return {
        "id": part.id,
        "building_ids": list(part.building_ids),
        "footprint_local": mapping(part.footprint_local),
        "height_mm": part.height_mm,
        "tier": part.tier.name,
        "position_on_base": list(part.position_on_base),
        "rotation_deg": part.rotation_deg,
        "species": part.species,
        "grain_axis": part.grain_axis,
        "joint": _joint_to_dict(part.joint) if part.joint is not None else None,
        "setups": [_setup_to_dict(s) for s in part.setups],
        "seat_mm": part.seat_mm,
        "pad_shape": mapping(part.pad_shape) if part.pad_shape is not None else None,
    }


def _joint_to_dict(joint: Joint) -> dict[str, Any]:
    return {
        "kind": joint.kind,
        "clearance_mm": joint.clearance_mm,
        "tenon_shape": mapping(joint.tenon_shape) if joint.tenon_shape is not None else None,
        "pocket_shape": mapping(joint.pocket_shape) if joint.pocket_shape is not None else None,
        "dowel_points": [list(p) for p in joint.dowel_points],
    }


def _setup_to_dict(setup: Setup) -> dict[str, Any]:
    return {"index": setup.index, "face_up": setup.face_up, "mesh_path": setup.mesh_path}
