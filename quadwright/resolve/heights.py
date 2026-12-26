"""Rule-based height resolution for buildings (FR-05).

Real OSM buildings rarely carry a height tag, so we fall back through
increasingly rough estimates. ADR-0005 keeps this rules-based: no ML
height model ships unless it beats this baseline on unseen campuses.
"""

from __future__ import annotations

import math
from typing import Any

from quadwright.config import Heights
from quadwright.model import HeightSource


def resolve_height(
    tags: dict[str, Any], name: str | None, heights: Heights
) -> tuple[float, HeightSource]:
    """Pick a building's height in meters and say where it came from.

    `tags` are the raw OSM properties for one feature (e.g. may contain
    "height" and/or "building:levels"). `name` is the building's OSM name,
    used to look up `heights.overrides` (keyed by name -- see
    configs/campuses/*.yaml, e.g. `heights.overrides: {"Old Main": 28}`).

    Most trusted first: a config override (someone corrected the data by
    hand), the OSM `height` tag, `building:levels` times
    `heights.meters_per_level`, then `heights.default_m`. A tag that isn't a
    usable height, such as "~15", "nan" or "-5", counts as missing.
    """
    if name is not None and name in heights.overrides:
        return heights.overrides[name], "override"

    height_tag = tags.get("height")
    if height_tag is not None:
        parsed = _parse_height_tag(height_tag)
        if parsed is not None:
            return parsed, "tag"

    levels_tag = tags.get("building:levels")
    if levels_tag is not None:
        levels = _positive_number(levels_tag)
        if levels is not None:
            return levels * heights.meters_per_level, "levels"

    return heights.default_m, "default"


def _parse_height_tag(value: Any) -> float | None:
    """Parse an OSM `height` tag value (e.g. "12", "12.5", "12 m") to meters.

    Returns None for forms this simple baseline doesn't handle (e.g. the
    approximate "~15" or imperial "15'") or a non-string value, so callers
    can fall through to the next rule instead of crashing on messy
    real-world tag data.
    """
    if not isinstance(value, str):
        return None
    return _positive_number(value.strip().removesuffix("m"))


def _positive_number(value: Any) -> float | None:
    """`value` as a number a building could really have, or None.

    float() also accepts "nan", "inf" and "-5". A zero height can't be
    extruded either, and one bad tag would then stop the whole build.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None
