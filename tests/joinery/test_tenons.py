"""FR-18: build each Part's Joint from a measured clearance_mm."""

import pytest
from shapely.geometry import MultiPolygon, Point, Polygon, box

from quadwright.joinery import tenons
from quadwright.joinery.tenons import (
    MissingClearanceError,
    _dowel_points,
    _needs_dowel_fallback,
    build_joint,
)


def test_fr18_needs_dowel_fallback_below_threshold():
    narrow = box(0, 0, 20, 1.0)  # narrowest side well under 2 tool diameters
    assert _needs_dowel_fallback(narrow, tool_diameter_mm=3.175) is True


def test_fr18_needs_dowel_fallback_above_threshold():
    roomy = box(0, 0, 20, 20)
    assert _needs_dowel_fallback(roomy, tool_diameter_mm=3.175) is False


def test_fr18_missing_clearance_raises():
    with pytest.raises(MissingClearanceError, match="maple"):
        build_joint(box(0, 0, 10, 10), "maple", None, tool_diameter_mm=3.0)


def test_fr18_tenon_shrinks_inward_by_clearance_on_every_edge(monkeypatch):
    monkeypatch.setattr(tenons, "_needs_dowel_fallback", lambda *_a: False)
    footprint = box(0, 0, 20, 20)

    joint = build_joint(footprint, "maple", clearance_mm=2.0, tool_diameter_mm=3.0)

    assert joint.kind == "tenon"
    assert isinstance(joint.tenon_shape, Polygon)
    assert joint.tenon_shape.bounds == pytest.approx((2.0, 2.0, 18.0, 18.0))


def test_fr18_dowel_fallback_places_two_points_inside_the_footprint(monkeypatch):
    monkeypatch.setattr(tenons, "_needs_dowel_fallback", lambda *_a: True)
    footprint = box(0, 0, 20, 10)  # wider than tall

    joint = build_joint(footprint, "maple", clearance_mm=0.15, tool_diameter_mm=3.0)

    assert joint.kind == "dowels"
    assert len(joint.dowel_points) == 2
    for x, y in joint.dowel_points:
        assert footprint.contains(Point(x, y))
    (x1, y1), (x2, y2) = joint.dowel_points
    assert y1 == y2  # placed along the wider axis
    assert x1 != x2


def test_fr18_dowel_points_land_on_material_for_a_u_shaped_footprint():
    # The centroid of a U sits in its open notch, not on material.
    u_shape = box(0, 0, 6, 6).difference(box(1, 2, 5, 6))
    assert not u_shape.contains(u_shape.centroid)

    for x, y in _dowel_points(u_shape):
        assert u_shape.contains(Point(x, y))


def test_fr18_dowel_points_share_the_largest_island_of_a_multipolygon():
    # A merged part of two separate buildings: the centroid falls in the gap.
    small, large = box(0, 0, 2, 2), box(5, 0, 11, 3)
    footprint = MultiPolygon([small, large])

    points = _dowel_points(footprint)

    assert all(large.contains(Point(x, y)) for x, y in points)


def test_fr18_pins_fit_inside_an_elongated_footprint():
    strip = box(0, 0, 6.3, 3.1)  # room for two 3mm holes end to end
    assert tenons._pins_fit(strip, _dowel_points(strip)) is True


def test_fr18_pins_do_not_fit_a_small_square():
    square = box(0, 0, 4.1, 4.1)  # the unc-charlotte case: holes overlap and overhang
    assert tenons._pins_fit(square, _dowel_points(square)) is False


def test_fr18_small_square_falls_back_to_a_tenon_when_pins_do_not_fit():
    joint = build_joint(box(0, 0, 4.1, 4.1), "maple", clearance_mm=0.15, tool_diameter_mm=3.175)

    assert joint.kind == "tenon"
    assert joint.tenon_shape.bounds == pytest.approx((0.15, 0.15, 3.95, 3.95))


def test_fr18_elongated_small_part_still_gets_dowels():
    joint = build_joint(box(0, 0, 5.9, 3.1), "maple", clearance_mm=0.15, tool_diameter_mm=3.0)
    assert joint.kind == "tenon"  # two 3 mm holes don't fit end to end
    joint = build_joint(box(0, 0, 6.3, 3.1), "maple", clearance_mm=0.15, tool_diameter_mm=3.0)
    assert joint.kind == "dowels"


def test_fr25_no_dowels_when_the_bit_is_wider_than_their_holes():
    strip = box(0, 0, 6.3, 3.3)
    joint = build_joint(strip, "maple", clearance_mm=0.15, tool_diameter_mm=3.175)
    assert joint.kind == "tenon"
    assert joint.pocket_shape.contains(joint.tenon_shape)
