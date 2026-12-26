"""FR-16: pick the machining setups a part needs, by tier."""

from quadwright.model import Tier
from quadwright.parts.setups import assign_setups


def test_fr16_block_gets_top_and_underside():
    setups = assign_setups(Tier.BLOCK)
    assert [(s.index, s.face_up) for s in setups] == [(0, "top"), (1, "bottom")]


def test_fr16_merge_gets_top_and_underside():
    # Still its own standalone part once it survives build_parts's merge
    # passes, just a simple one -- same as BLOCK.
    setups = assign_setups(Tier.MERGE)
    assert [s.face_up for s in setups] == ["top", "bottom"]


def test_fr16_rotated_gets_all_six_faces():
    setups = assign_setups(Tier.ROTATED)
    assert [s.face_up for s in setups] == ["top", "north", "south", "east", "west", "bottom"]
    assert [s.index for s in setups] == [0, 1, 2, 3, 4, 5]


def test_fr16_hero_gets_the_same_full_set_as_rotated():
    assert assign_setups(Tier.HERO) == assign_setups(Tier.ROTATED)


def test_fr16_setups_have_no_mesh_path_yet():
    # Per-setup mesh export (one STL per machining orientation) is a
    # later increment; for now these are just the plan, not files.
    for setup in assign_setups(Tier.ROTATED):
        assert setup.mesh_path is None
