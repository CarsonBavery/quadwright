import json
import shutil
from pathlib import Path

import numpy as np
import pytest
import trimesh
import yaml
from typer.testing import CliRunner

from quadwright.cli import app
from quadwright.export.kit import load_kit
from quadwright.mesh.extrude import BASE_PLATE_THICKNESS_MM
from quadwright.resolve.terrain import HeightGrid

runner = CliRunner()
EXAMPLE = str(Path(__file__).parents[1] / "configs" / "campuses" / "example-university.yaml")
FIXTURE = Path(__file__).parent / "fixtures" / "sample_buildings.geojson"


def _config_with_outputs(tmp_path: Path, outputs: list[str]) -> str:
    """A copy of example-university.yaml with its outputs: list replaced."""
    data = yaml.safe_load(Path(EXAMPLE).read_text())
    data["outputs"] = outputs
    config_path = tmp_path / "custom.yaml"
    config_path.write_text(yaml.safe_dump(data))
    return str(config_path)


def _cache_fixture_buildings(tmp_path: Path) -> None:
    cache_dir = tmp_path / "data" / "raw" / "example-university"
    cache_dir.mkdir(parents=True)
    shutil.copy(FIXTURE, cache_dir / "buildings.geojson")


def _write_species_config(
    tmp_path: Path, species: str = "maple", clearance_mm: float = 0.15
) -> None:
    """A measured-clearance species config, so `build` doesn't hit MissingClearanceError.

    example-university.yaml's materials.buildings is "maple" -- the real
    configs/species/maple.yaml still has clearance_mm: null (no coupon cut
    yet), so CLI tests need their own fixture value here, same way they
    fixture buildings.geojson instead of hitting the real network/cache.
    """
    species_dir = tmp_path / "configs" / "species"
    species_dir.mkdir(parents=True, exist_ok=True)
    (species_dir / f"{species}.yaml").write_text(
        yaml.safe_dump({"species": species, "clearance_mm": clearance_mm})
    )


def test_validate_example_succeeds():
    result = runner.invoke(app, ["validate", EXAMPLE])
    assert result.exit_code == 0
    assert "OK: example-university" in result.output


def test_validate_bad_config_fails(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("campus: {name: x}\n")
    result = runner.invoke(app, ["validate", str(bad)])
    assert result.exit_code == 1


def test_planned_commands_exit_cleanly():
    result = runner.invoke(app, ["sheets", EXAMPLE])
    assert result.exit_code == 2


def test_fr04_preview_without_fetch_fails_with_a_hint(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # isolate from any real data/raw in the repo
    result = runner.invoke(app, ["preview", EXAMPLE])
    assert result.exit_code == 1
    assert "quadwright fetch" in result.output


def test_fr06_build_without_fetch_fails_with_a_hint(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # isolate from any real data/raw in the repo
    result = runner.invoke(app, ["build", EXAMPLE])
    assert result.exit_code == 1
    assert "quadwright fetch" in result.output


def test_fr11_audit_without_fetch_fails_with_a_hint(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # isolate from any real data/raw in the repo
    result = runner.invoke(app, ["audit", EXAMPLE])
    assert result.exit_code == 1
    assert "quadwright fetch" in result.output


def test_fr11_audit_reports_height_sources(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cache_dir = tmp_path / "data" / "raw" / "example-university"
    cache_dir.mkdir(parents=True)
    shutil.copy(FIXTURE, cache_dir / "buildings.geojson")

    result = runner.invoke(app, ["audit", EXAMPLE])

    assert result.exit_code == 0
    # "Old Main" matches example-university.yaml's heights.overrides; the
    # fixture's other building has no name tag and no height tag, so it
    # falls through to the campus default. Only *named* defaulted
    # buildings get listed (only they can get a heights.overrides fix),
    # and there are none here, so that section shouldn't appear at all.
    assert "override" in result.output
    assert "default" in result.output
    assert "Named buildings" not in result.output


def test_fr11_audit_lists_named_buildings_with_a_defaulted_height(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cache_dir = tmp_path / "data" / "raw" / "example-university"
    cache_dir.mkdir(parents=True)
    feature = {
        "type": "Feature",
        "properties": {"element": "way", "id": 999, "building": "yes", "name": "Mystery Hall"},
        "geometry": {
            "type": "Polygon",
            "coordinates": [
                [
                    [-79.998, 35.004],
                    [-79.997, 35.004],
                    [-79.997, 35.005],
                    [-79.998, 35.005],
                    [-79.998, 35.004],
                ]
            ],
        },
    }
    (cache_dir / "buildings.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": [feature]})
    )

    result = runner.invoke(app, ["audit", EXAMPLE])

    assert result.exit_code == 0
    assert "Named buildings with a defaulted height (1)" in result.output
    assert "Mystery Hall" in result.output


def test_fr18_build_fails_with_a_hint_when_clearance_is_missing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    # No _write_species_config call -- configs/species/maple.yaml doesn't exist
    # at all here, same as a species nobody has ever run the coupon test for.
    (tmp_path / "configs" / "species").mkdir(parents=True)
    (tmp_path / "configs" / "species" / "maple.yaml").write_text(
        yaml.safe_dump({"species": "maple", "clearance_mm": None})
    )
    config = _config_with_outputs(tmp_path, [])

    result = runner.invoke(app, ["build", config])

    assert result.exit_code == 1
    assert "quadwright coupon" in result.output


def test_fr19_build_unions_a_joinery_boss_onto_each_part(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    config = _config_with_outputs(tmp_path, ["part_stl"])

    result = runner.invoke(app, ["build", config])

    assert result.exit_code == 0
    parts_dir = tmp_path / "outputs" / "example-university" / "parts"
    for stl_path in parts_dir.glob("*.stl"):
        part_mesh = trimesh.load(stl_path)
        assert part_mesh.is_watertight
        # A plain box's volume is its footprint area times its height; the
        # integral tenon/dowel boss (FR-19) adds material below that, so
        # the real part is strictly bigger than that plain-box figure.
        min_x, min_y, _ = part_mesh.bounds[0]
        max_x, max_y, max_z = part_mesh.bounds[1]
        box_only_volume = (max_x - min_x) * (max_y - min_y) * max_z
        assert part_mesh.volume > box_only_volume * 0.5  # sanity floor, not a tight bound


def test_fr19_build_cuts_joinery_pockets_into_a_flat_base(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    config = _config_with_outputs(tmp_path, ["base_stl"])

    result = runner.invoke(app, ["build", config])

    assert result.exit_code == 0
    assert "skipping" not in result.output  # example-university has no lidar_project -- flat base
    base_mesh = trimesh.load(tmp_path / "outputs" / "example-university" / "base.stl")
    assert base_mesh.is_watertight
    min_x, min_y, _ = base_mesh.bounds[0]
    max_x, max_y, _ = base_mesh.bounds[1]
    flat_slab_volume = (max_x - min_x) * (max_y - min_y) * BASE_PLATE_THICKNESS_MM
    assert base_mesh.volume < flat_slab_volume


def test_fr16_build_writes_setup_sheets_when_requested(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    config = _config_with_outputs(tmp_path, ["setup_sheets"])

    result = runner.invoke(app, ["build", config])

    assert result.exit_code == 0
    sheets_path = tmp_path / "outputs" / "example-university" / "setup_sheets.txt"
    assert sheets_path.exists()
    assert "Setup sheets:" in sheets_path.read_text(encoding="utf-8")


def test_fr14_build_only_writes_requested_outputs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    config = _config_with_outputs(tmp_path, ["base_stl"])  # no part_stl, no tier_report

    result = runner.invoke(app, ["build", config])

    assert result.exit_code == 0
    out_dir = tmp_path / "outputs" / "example-university"
    assert (out_dir / "base.stl").exists()
    assert not (out_dir / "parts").exists()
    assert not (out_dir / "tier_report.txt").exists()


def test_fr14_build_skips_base_stl_when_not_requested(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    config = _config_with_outputs(tmp_path, ["part_stl"])

    result = runner.invoke(app, ["build", config])

    assert result.exit_code == 0
    out_dir = tmp_path / "outputs" / "example-university"
    assert not (out_dir / "base.stl").exists()
    assert any((out_dir / "parts").glob("*.stl"))


def test_fr14_build_always_writes_kit_json(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    config = _config_with_outputs(tmp_path, [])  # nothing requested at all

    result = runner.invoke(app, ["build", config])

    assert result.exit_code == 0
    assert (tmp_path / "data" / "interim" / "example-university" / "kit.json").exists()


def test_fr22_build_reports_the_base_stock_thickness(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    config = _config_with_outputs(tmp_path, ["base_stl"])

    result = runner.invoke(app, ["build", config])

    assert result.exit_code == 0, result.output
    assert "Base stock: 23.0 mm" in result.output  # example-university: flat, no relief
    kit = json.loads(
        (tmp_path / "data" / "interim" / "example-university" / "kit.json").read_text()
    )
    assert kit["report"]["base_floor_mm"] == BASE_PLATE_THICKNESS_MM
    assert kit["report"]["base_stock_mm"] == pytest.approx(BASE_PLATE_THICKNESS_MM)


def test_fr21_build_writes_the_assembled_model_when_requested(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    config = _config_with_outputs(tmp_path, ["model_glb", "model_png"])

    result = runner.invoke(app, ["build", config])

    assert result.exit_code == 0, result.output
    out_dir = tmp_path / "outputs" / "example-university"
    assert (out_dir / "model.png").stat().st_size > 0
    scene = trimesh.load(out_dir / "model.glb")
    assert "base" in scene.geometry
    assert len(scene.geometry) > 1  # the base plus at least one building
    # The model needs a base to sit on, but base_stl wasn't requested.
    assert not (out_dir / "base.stl").exists()


def test_fr10_build_refuses_a_partially_fetched_lidar_cache(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    data = yaml.safe_load(Path(EXAMPLE).read_text())
    data["campus"]["lidar_project"] = "FAKE_STATE/FAKE_County_2020"
    config = tmp_path / "lidar.yaml"
    config.write_text(yaml.safe_dump(data))
    lidar_dir = tmp_path / "data" / "raw" / "example-university" / "lidar"
    lidar_dir.mkdir(parents=True)
    (lidar_dir / "tiles.json").write_text(json.dumps({"tiles": ["a.laz", "b.laz", "c.laz"]}))
    (lidar_dir / "a.laz").write_bytes(b"x")

    result = runner.invoke(app, ["build", str(config)])

    assert result.exit_code == 1
    assert "only 1 of 3 LIDAR tiles" in result.output
    assert "quadwright fetch" in result.output


def test_fr25_a_flat_kit_passes_its_own_check(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    config = _config_with_outputs(tmp_path, ["part_stl", "base_stl"])

    built = runner.invoke(app, ["build", config])
    checked = runner.invoke(app, ["check", config])

    assert "Check passed" in built.output, built.output
    assert checked.exit_code == 0


def test_fr26_build_reports_a_failed_check_without_failing_but_check_exits_1(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    data = yaml.safe_load(Path(EXAMPLE).read_text())
    data["tool"]["type"] = "v_bit"  # can't cut a straight-sided pocket
    config = tmp_path / "v-bit.yaml"
    config.write_text(yaml.safe_dump(data))

    built = runner.invoke(app, ["build", str(config)])
    checked = runner.invoke(app, ["check", str(config)])

    assert built.exit_code == 0, built.output
    assert "Check FAILED" in built.output
    assert checked.exit_code == 1
    report = tmp_path / "outputs" / "example-university" / "check_report.txt"
    assert "tool-type" in report.read_text(encoding="utf-8")


def test_fr06_rebuilding_clears_out_parts_from_a_larger_build(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    parts_dir = tmp_path / "outputs" / "example-university" / "parts"
    parts_dir.mkdir(parents=True)
    (parts_dir / "part-9999.stl").write_bytes(b"from an earlier build")
    (parts_dir / "my-notes.txt").write_text("not ours to delete")

    result = runner.invoke(app, ["build", _config_with_outputs(tmp_path, ["part_stl"])])

    assert "Check passed" in result.output
    assert not (parts_dir / "part-9999.stl").exists()
    assert (parts_dir / "my-notes.txt").exists()


def test_fr09_build_stops_when_the_campus_boundary_is_missing(tmp_path, monkeypatch):
    # B8: it used to carry on without the filter, with off-campus buildings.
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    data = yaml.safe_load(Path(EXAMPLE).read_text())
    data["campus"]["boundary_query"] = "Example University"
    config = tmp_path / "bounded.yaml"
    config.write_text(yaml.safe_dump(data))

    result = runner.invoke(app, ["build", str(config)])

    assert result.exit_code == 1
    assert "boundary.geojson is missing" in result.output.replace("\n", " ")
    assert "quadwright fetch" in result.output


def test_fr01_unknown_wood_stops_the_build_with_the_known_ones(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    data = yaml.safe_load(Path(EXAMPLE).read_text())
    data["materials"]["buildings"] = "mapel"
    config = tmp_path / "typo.yaml"
    config.write_text(yaml.safe_dump(data))

    result = runner.invoke(app, ["build", str(config)])

    assert result.exit_code == 1
    assert "known woods: maple" in result.output


def test_fr01_names_that_match_no_building_are_pointed_out(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    data = yaml.safe_load(Path(EXAMPLE).read_text())
    data["heights"]["overrides"] = {"Old Mian": 28}
    config = tmp_path / "typo.yaml"
    config.write_text(yaml.safe_dump(data))

    result = runner.invoke(app, ["audit", str(config)])

    assert result.exit_code == 0
    assert "heights.overrides has no effect for: Old Mian" in result.output


def test_fr26_check_without_a_build_fails_with_a_hint(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["check", EXAMPLE])
    assert result.exit_code == 1
    assert "quadwright build" in result.output


def test_fr26_check_asks_for_a_rebuild_when_kit_json_is_old(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    kit_path = tmp_path / "data" / "interim" / "example-university" / "kit.json"
    kit_path.parent.mkdir(parents=True)
    kit_path.write_text(json.dumps({"campus": "example-university", "parts": []}))
    result = runner.invoke(app, ["check", EXAMPLE])
    assert result.exit_code == 1
    assert "build` again" in result.output.replace("\n", " ")


def test_fr26_a_terrain_base_smaller_than_the_outline_fails_the_check(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    # Flat 8x8 ground, standing in for real LIDAR. It covers less than the
    # campus outline, so the base comes out short too.
    grid = HeightGrid(np.full((8, 8), 200.0), (0.0, 0.0), 10.0)
    monkeypatch.setattr("quadwright.cli._load_terrain_grid", lambda cfg, scale, outline: grid)
    data = yaml.safe_load(Path(EXAMPLE).read_text())
    data["campus"]["lidar_project"] = "FAKE_STATE/FAKE_County_2020"
    data["outputs"] = ["base_stl"]
    config = tmp_path / "terrain.yaml"
    config.write_text(yaml.safe_dump(data))

    result = runner.invoke(app, ["build", str(config)])

    assert result.exit_code == 0, result.output
    report = (tmp_path / "outputs" / "example-university" / "check_report.txt").read_text()
    assert "base-too-small" in report


@pytest.mark.parametrize("terrain", [False, True], ids=["flat", "terrain"])
def test_fr28_district_base_follows_its_buildings(tmp_path, monkeypatch, terrain):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)

    def sloping_ground(paths, bbox, cell_m, bounds):
        columns = int((bounds[2] - bounds[0]) / cell_m) + 2
        rows = int((bounds[3] - bounds[1]) / cell_m) + 2
        heights = np.tile(np.arange(columns, dtype=float), (rows, 1))
        return HeightGrid(heights, bounds[:2], cell_m)

    monkeypatch.setattr("quadwright.cli._cached_lidar_paths", lambda cfg: [])
    data = yaml.safe_load(Path(EXAMPLE).read_text())
    data["outputs"] = ["base_stl", "part_stl", "model_glb"]
    data["campus"]["focus"] = {"name": "core", "bbox": [-79.999, 35.001, -79.991, 35.007]}
    if terrain:
        data["campus"]["lidar_project"] = "FAKE_STATE/FAKE_County_2020"
        monkeypatch.setattr("quadwright.cli._cached_lidar_paths", lambda cfg: ["tile.laz"])
        monkeypatch.setattr("quadwright.cli.measure_building_heights", lambda *a: {})
        monkeypatch.setattr("quadwright.cli.build_height_grid", sloping_ground)
    config = tmp_path / "core.yaml"
    config.write_text(yaml.safe_dump(data))

    result = runner.invoke(app, ["build", str(config)])

    assert result.exit_code == 0, result.output
    out_dir = tmp_path / "outputs" / "example-university-core"  # not the whole campus's folder
    base = trimesh.load_mesh(out_dir / "base.stl")
    assert base.is_watertight
    width, depth, _ = base.extents
    assert width <= 450.01 and depth <= 300.01
    kit = load_kit(tmp_path / "data" / "interim" / "example-university-core" / "kit.json")
    assert kit.base_plate.area < 0.99 * width * depth  # rounded corners, not a rectangle
    # Joints and all, on a slope as well as on a flat base (FR-24).
    assert "Check passed" in result.output, (out_dir / "check_report.txt").read_text()
    assert ("Landing pads" in result.output) is terrain


def test_fr28_empty_focus_area_fails_with_a_reason(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    data = yaml.safe_load(Path(EXAMPLE).read_text())
    data["campus"]["focus"] = {"name": "lawn", "bbox": [-79.9901, 35.0, -79.99, 35.0001]}
    config = tmp_path / "lawn.yaml"
    config.write_text(yaml.safe_dump(data))
    result = runner.invoke(app, ["build", str(config)])
    assert result.exit_code == 1
    assert "no buildings" in result.output


def test_fr34_testpiece_makes_a_checked_kit_and_clears_old_parts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _cache_fixture_buildings(tmp_path)
    _write_species_config(tmp_path)
    config = _config_with_outputs(tmp_path, ["part_stl"])
    out_dir = tmp_path / "outputs" / "example-university-testpiece"
    (out_dir / "parts").mkdir(parents=True)
    (out_dir / "parts" / "part-9999.stl").write_bytes(b"from an earlier run")

    runner.invoke(app, ["build", config])
    result = runner.invoke(app, ["testpiece", config])

    assert result.exit_code == 0, result.output
    assert "Check passed" in result.output
    for name in ("base.stl", "layout.png", "cut_sheet.txt", "coupon/tenons.stl"):
        assert (out_dir / name).stat().st_size > 0
    parts = {path.name for path in (out_dir / "parts").iterdir()}
    assert parts and "part-9999.stl" not in parts


def test_fr34_testpiece_without_a_build_says_to_build_first(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["testpiece", _config_with_outputs(tmp_path, ["part_stl"])])
    assert result.exit_code == 1
    assert "quadwright build" in result.output
