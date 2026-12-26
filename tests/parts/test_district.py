"""FR-28: a district's base follows its buildings, whatever shape they make."""

import pytest
from shapely.geometry import MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

from quadwright.config import Scale, Tiers
from quadwright.model import Building
from quadwright.parts.district import District, outline_around, select_district

FAR = 1000.0  # meters; an origin far from 0, as real UTM coordinates are


def _b(id: str, x: float, y: float, w: float = 60, h: float = 60) -> Building:
    return Building(id, box(FAR + x, FAR + y, FAR + x + w, FAR + y + h), name=id)


def _select(
    buildings, focus=(-10, -10, 400, 400), scale=None, rim_mm=10.0, tool_mm=3.175
) -> District:
    area = box(*(FAR + v for v in focus))
    return select_district(buildings, area, scale or Scale(ratio=2500), rim_mm, tool_mm, Tiers())


def _ids(buildings) -> set[str]:
    return {b.osm_id for b in buildings}


# An L of buildings with an empty top-right corner.
L_CAMPUS = [_b("corner", 0, 0), _b("east1", 120, 0), _b("east2", 240, 0)] + [
    _b("north1", 0, 120),
    _b("north2", 0, 240),
]


def test_fr28_outline_leaves_the_rim_and_fills_courtyards():
    ring = box(0, 0, 40, 40).difference(box(10, 10, 30, 30))
    outline = outline_around([ring], rim_mm=10)
    assert isinstance(outline, Polygon) and not outline.interiors
    assert outline.exterior.distance(ring) == pytest.approx(10, abs=0.05)


def test_fr28_outline_of_distant_buildings_is_separate_pieces():
    assert isinstance(outline_around([box(0, 0, 5, 5), box(200, 0, 205, 5)], 10), MultiPolygon)


def test_fr28_base_follows_an_l_shaped_campus():
    district = _select(L_CAMPUS)
    assert _ids(district.buildings) == _ids(L_CAMPUS)
    assert all(district.outline_m.contains(b.footprint) for b in L_CAMPUS)
    # The rectangle around them would include this empty corner; the base doesn't.
    assert not district.outline_m.contains(Point(FAR + 290, FAR + 290))


def test_fr28_target_size_includes_the_rim():
    district = _select(L_CAMPUS, scale=Scale(target_size_mm=(450, 300)))
    min_x, min_y, max_x, max_y = district.outline_m.bounds
    width_mm = (max_x - min_x) * district.scale_mm_per_m
    depth_mm = (max_y - min_y) * district.scale_mm_per_m
    assert width_mm <= 450.01
    assert depth_mm == pytest.approx(300, abs=0.1)


def test_fr28_building_centered_on_the_base_joins_and_a_clipped_one_does_not():
    # Both are outside the focus area. "gap" sits between two chosen
    # buildings; "beside" only has its edge under the rim.
    gap = _b("gap", 100, 10, 40, 40)
    beside = _b("beside", 260, 0, 200, 60)
    chosen = [_b("a", 0, 0), _b("b", 180, 0)]
    focus = unary_union([b.footprint for b in chosen])
    whole = select_district([*chosen, gap, beside], focus, Scale(ratio=2500), 10.0, 3.175, Tiers())
    assert _ids(whole.buildings) == {"a", "b", "gap"}
    assert _ids(whole.neighbors) == {"beside"}


def test_fr28_stranded_and_unmillable_buildings_are_left_out():
    far_away = _b("far", 1500, 0)
    shed = _b("shed", 0, 300, 3, 3)  # 1.2 mm at 1:2500: no part, so no bump in the base for it
    district = _select([*L_CAMPUS[:3], far_away, shed], focus=(-10, -10, 2000, 400))
    assert _ids(district.buildings) == {"corner", "east1", "east2"}
    assert _ids(district.left_out) == {"far", "shed"}
    assert not district.outline_m.intersects(shed.footprint)


@pytest.mark.parametrize("gap_m", [70, 150, 400])
def test_fr28_a_spread_out_district_keeps_its_buildings(gap_m):
    # Dropping all but the largest cluster used to feed on itself: a larger
    # scale, wider gaps, and in the end a kit of one building.
    step = 40 + gap_m
    spread = [_b(f"{i}{j}", i * step, j * step, 40, 40) for i in range(3) for j in range(3)]
    district = _select(spread, (-10, -10, 3 * step, 3 * step), Scale(target_size_mm=(450, 300)))
    assert len(district.buildings) == 9
    assert district.left_out == []


def test_fr28_empty_or_unmillable_focus_is_an_error():
    with pytest.raises(ValueError, match="no buildings"):
        _select(L_CAMPUS, focus=(5000, 5000, 5100, 5100))
    with pytest.raises(ValueError, match="narrower than the tool"):
        _select([_b("shed", 0, 0, 3, 3)])
