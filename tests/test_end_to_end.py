"""FR-27: a whole made-up campus, from raw data files to a kit that passes the check.

Other tests feed one stage at a time. This one writes what `fetch` would
have downloaded (OSM GeoJSON, a boundary, a LIDAR tile) and runs the real
commands on it, so a change that breaks the handover between two stages
is caught even when each stage's own tests pass.
"""

import hashlib
import json
from pathlib import Path

import laspy
import numpy as np
import pyproj
import pytest
import shapely
import yaml
from shapely.affinity import rotate, translate
from shapely.geometry import Point, Polygon, box, mapping
from shapely.ops import transform
from typer.testing import CliRunner

from quadwright.cli import app
from quadwright.export.kit import load_kit

runner = CliRunner()

# A 600 x 400 m campus near Charlotte, laid out in meters from this UTM corner.
UTM = "+proj=utm +zone=17 +north +datum=WGS84 +units=m +no_defs"
CORNER = (523_000.0, 3_907_000.0)
WIDTH_M, DEPTH_M = 600.0, 400.0

L_SHAPE = Polygon([(0, 0), (60, 0), (60, 20), (20, 20), (20, 60), (0, 60)])
COURTYARD = box(0, 0, 60, 50).difference(box(20, 15, 40, 35))
# name: (outline in campus meters, roof height in meters). Each is here because
# its kind has broken a kit before.
BUILDINGS = {
    "Library": (translate(L_SHAPE, 80, 80), 18.0),
    "Quad Hall": (translate(COURTYARD, 200, 90), 14.0),
    "Diagonal Hall": (rotate(box(320, 90, 390, 115), 35), 15.0),
    "West Wing": (box(100, 220, 140, 250), 12.0),  # shares a wall with East Wing
    "East Wing": (box(140, 225, 170, 245), 20.0),
    # 4 m apart on a slope: too close for the bit to leave a wall between their pads.
    "Lower Lab": (box(260, 220, 300, 260), 16.0),
    "Upper Lab": (box(304, 220, 344, 260), 16.0),
    "Tower": (box(430, 230, 445, 245), 55.0),
    "Kiosk": (box(400, 300, 403, 303), 4.0),  # smaller than the bit, so it's dropped
}
OFF_CAMPUS = box(540, 340, 580, 370)


def _ground_m(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """A hillside with a couple of bumps, in meters above sea level."""
    return 200 + 0.05 * x + 0.02 * y + 3 * np.sin(x / 60) * np.cos(y / 50)


def _to_lonlat(geometry):
    to_wgs84 = pyproj.Transformer.from_crs(UTM, "EPSG:4326", always_xy=True).transform
    return transform(to_wgs84, translate(geometry, *CORNER))


def _write_campus(root: Path, focus: bool) -> str:
    """Everything `fetch` would have cached, plus the configs. Returns the config's path."""
    raw = root / "data" / "raw" / "mini"
    (raw / "lidar").mkdir(parents=True)
    outlines = {name: outline for name, (outline, _) in BUILDINGS.items()}
    features = [
        {
            "type": "Feature",
            "properties": {"element": "way", "id": i, "name": name, "building": "yes"},
            "geometry": mapping(_to_lonlat(outline)),
        }
        for i, (name, outline) in enumerate({**outlines, "Gas Station": OFF_CAMPUS}.items())
    ]
    collection = {"type": "FeatureCollection", "features": features}
    (raw / "buildings.geojson").write_text(json.dumps(collection))
    campus = {"type": "Feature", "properties": {}, "geometry": mapping(_to_lonlat(_grounds()))}
    boundary = {"type": "FeatureCollection", "features": [campus]}
    (raw / "boundary.geojson").write_text(json.dumps(boundary))
    _write_lidar(raw / "lidar" / "tile.laz")

    species = root / "configs" / "species"
    species.mkdir(parents=True)
    (species / "maple.yaml").write_text("species: maple\nclearance_mm: 0.15\n")
    config = {
        "campus": {
            "name": "mini",
            # Rounded outward a little, as a hand-drawn bbox would be.
            "bbox": [float(v) for v in _to_lonlat(box(-5, -5, WIDTH_M + 5, DEPTH_M + 5)).bounds],
            "boundary_query": "Mini University",
            "lidar_project": "SYNTHETIC/Tile",
        },
        "scale": {"target_size_mm": [300, 200], "vertical_exaggeration": 1.0},
        "tool": {"diameter_mm": 3.175},
        "materials": {"base": "walnut", "buildings": "maple"},
        "outputs": ["part_stl", "base_stl", "tier_report", "setup_sheets", "model_glb"],
    }
    if focus:
        west, south, east, north = _to_lonlat(box(60, 60, 400, 280)).bounds
        config["campus"]["focus"] = {"name": "core", "bbox": [west, south, east, north]}
    path = root / "mini.yaml"
    path.write_text(yaml.safe_dump(config))
    return str(path)


def _grounds() -> Polygon:
    """The campus proper: the whole rectangle but for its northeast corner."""
    return box(0, 0, WIDTH_M, DEPTH_M).difference(Point(WIDTH_M, DEPTH_M).buffer(120))


def _write_lidar(path: Path) -> None:
    """Ground returns every 3 m, except under roofs, which get returns every 1 m."""
    x, y = (a.ravel() for a in np.meshgrid(np.arange(-20, 621, 3.0), np.arange(-20, 421, 3.0)))
    roofs = shapely.union_all([outline for outline, _ in BUILDINGS.values()])
    open_ground = ~shapely.contains_xy(roofs, x, y)
    xs, ys = [x[open_ground]], [y[open_ground]]
    zs, classes = [_ground_m(xs[0], ys[0])], [np.full(len(xs[0]), 2)]
    for outline, height_m in BUILDINGS.values():
        x0, y0, x1, y1 = outline.bounds
        grid = np.meshgrid(np.arange(x0 + 0.5, x1), np.arange(y0 + 0.5, y1))
        x, y = (a.ravel() for a in grid)
        inside = shapely.contains_xy(outline, x, y)
        x, y = x[inside], y[inside]
        corners = np.array(outline.exterior.coords)
        lowest = _ground_m(corners[:, 0], corners[:, 1]).min()
        xs.append(x)
        ys.append(y)
        zs.append(np.full(len(x), lowest + height_m))
        classes.append(np.full(len(x), 6))

    header = laspy.LasHeader(point_format=6, version="1.4")
    header.add_crs(pyproj.CRS.from_epsg(32617))  # the same UTM zone, as real tiles have
    header.scales = [0.01, 0.01, 0.01]
    header.offsets = [*CORNER, 0.0]
    las = laspy.LasData(header)
    las.x = np.concatenate(xs) + CORNER[0]
    las.y = np.concatenate(ys) + CORNER[1]
    las.z = np.concatenate(zs)
    las.classification = np.concatenate(classes).astype(np.uint8)
    las.write(str(path))


def _digests(folder: Path) -> dict[str, str]:
    files = [path for path in sorted(folder.rglob("*")) if path.is_file()]
    return {
        str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in files
    }


@pytest.mark.parametrize("focus", [False, True], ids=["campus", "district"])
def test_fr27_a_hilly_campus_builds_into_a_kit_that_passes(tmp_path, monkeypatch, focus):
    monkeypatch.chdir(tmp_path)
    config = _write_campus(tmp_path, focus)
    name = "mini-core" if focus else "mini"

    built = runner.invoke(app, ["build", config])
    assert built.exit_code == 0, built.output
    out_dir = tmp_path / "outputs" / name
    assert "Check passed" in built.output, (out_dir / "check_report.txt").read_text()
    assert runner.invoke(app, ["check", config]).exit_code == 0

    kit = load_kit(tmp_path / "data" / "interim" / name / "kit.json")
    ids = {building: f"way/{i}" for i, building in enumerate(BUILDINGS)}
    part_of = {osm_id: part for part in kit.parts for osm_id in part.building_ids}
    assert part_of[ids["West Wing"]] is part_of[ids["East Wing"]]
    assert f"way/{len(BUILDINGS)}" not in part_of  # the gas station is off campus
    assert ids["Kiosk"] not in part_of
    expected = set(BUILDINGS) - {"Kiosk"} - ({"Tower"} if focus else set())
    assert set(part_of) >= {ids[b] for b in expected}

    # Heights came from the LIDAR roofs, not from the 12 m default.
    library = part_of[ids["Library"]]
    measured_m = library.height_mm / kit.fab.scale_mm_per_m
    assert measured_m == pytest.approx(BUILDINGS["Library"][1], abs=1.0)
    # On a hill, so parts sit at different levels in their own landing pads.
    assert len({round(part.seat_mm, 1) for part in kit.parts}) > 3
    assert all(part.pad_shape is not None for part in kit.parts)
    lower, upper = part_of[ids["Lower Lab"]], part_of[ids["Upper Lab"]]
    if lower is not upper:
        assert lower.seat_mm <= upper.seat_mm


def test_fr27_building_twice_gives_the_same_kit(tmp_path, monkeypatch):
    # Someone who recuts one lost part needs it to be the same part.
    monkeypatch.chdir(tmp_path)
    config = _write_campus(tmp_path, focus=True)
    runner.invoke(app, ["build", config])
    first = _digests(tmp_path / "outputs") | _digests(tmp_path / "data" / "interim")
    runner.invoke(app, ["build", config])
    second = _digests(tmp_path / "outputs") | _digests(tmp_path / "data" / "interim")
    assert first and second == first
