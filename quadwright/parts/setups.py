"""Pick the machining setups a part needs, by tier (FR-16).

The Tier enum's own comments already spell out the rule (see
quadwright.model.Tier): BLOCK is "top setup only", ROTATED is "top plus
side setups". Both also need the underside, for the joint.
This just turns that into real Setup instances.
"""

from __future__ import annotations

from quadwright.model import Setup, Tier

# HERO's "hand-tuned" refers to which buildings get that tier -- a human
# picks them via tiers.overrides -- not to a different setup count. A
# landmark is exactly the kind of part that benefits from full side
# detail, so it gets the same setups as ROTATED.
_FULL_SETUP_TIERS = (Tier.ROTATED, Tier.HERO)
_SIDE_FACES = ("north", "south", "east", "west")


def assign_setups(tier: Tier) -> tuple[Setup, ...]:
    """Build the ordered Setup tuple for a part of this tier."""
    sides = _SIDE_FACES if tier in _FULL_SETUP_TIERS else ()
    # Every part has a joint on its underside, narrower than the building
    # above it, so it can only be cut with the part flipped over (FR-25).
    # Listed last, but which face to cut first is the woodworker's choice.
    faces = ("top", *sides, "bottom")
    return tuple(Setup(index=i, face_up=face) for i, face in enumerate(faces))
