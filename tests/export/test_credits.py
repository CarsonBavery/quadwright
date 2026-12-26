"""FR-36: the map data's credit travels with the kit."""

from quadwright.export.credits import LIDAR_CREDIT, OSM_CREDIT, build_credits, credit_line


def test_fr36_credits_openstreetmap_and_its_license():
    text = build_credits("example-university", uses_lidar=False)
    assert OSM_CREDIT in text
    assert "Open Database License" in text
    assert "USGS" not in text


def test_fr36_credits_usgs_only_when_lidar_was_used():
    assert LIDAR_CREDIT in build_credits("example-university", uses_lidar=True)
    assert LIDAR_CREDIT in credit_line(uses_lidar=True)
    assert credit_line(uses_lidar=False) == f"{OSM_CREDIT}."
