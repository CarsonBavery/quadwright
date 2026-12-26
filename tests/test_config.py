"""FR-01: load and validate a campus config."""

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from quadwright.config import Tiers, UnknownSpeciesError, load_config, load_species_config

EXAMPLE = Path(__file__).parents[1] / "configs" / "campuses" / "example-university.yaml"
SPECIES_DIR = Path(__file__).parents[1] / "configs" / "species"


@pytest.fixture
def example_data() -> dict:
    return yaml.safe_load(EXAMPLE.read_text())


def _write(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "campus.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def test_fr01_example_config_loads():
    cfg = load_config(EXAMPLE)
    assert cfg.campus.name == "example-university"
    assert cfg.tool.radius_mm == pytest.approx(1.5875)


def test_fr01_rejects_both_scale_options(tmp_path, example_data):
    example_data["scale"]["ratio"] = 2500
    with pytest.raises(ValidationError, match="exactly one"):
        load_config(_write(tmp_path, example_data))


def test_fr01_rejects_neither_scale_option(tmp_path, example_data):
    del example_data["scale"]["target_size_mm"]
    with pytest.raises(ValidationError, match="exactly one"):
        load_config(_write(tmp_path, example_data))


def test_fr01_rejects_inverted_bbox(tmp_path, example_data):
    w, s, e, n = example_data["campus"]["bbox"]
    example_data["campus"]["bbox"] = [e, s, w, n]
    with pytest.raises(ValidationError, match="west < east"):
        load_config(_write(tmp_path, example_data))


def test_fr01_rejects_unknown_keys(tmp_path, example_data):
    example_data["tool"]["diamter_mm"] = 3  # typo should fail, not be ignored
    with pytest.raises(ValidationError):
        load_config(_write(tmp_path, example_data))


def test_fr01_rejects_bad_tier_override(tmp_path, example_data):
    example_data["tiers"]["overrides"]["Library"] = 7
    with pytest.raises(ValidationError, match="0-3"):
        load_config(_write(tmp_path, example_data))


def test_fr18_example_species_config_loads():
    # Not asserting on clearance_mm's value here -- configs/species/maple.yaml
    # is live project state (a placeholder today, a real measurement later),
    # not a fixture this test should pin down. test_fr18_species_config_rejects_null
    # below covers the still-unmeasured case with its own tmp_path fixture.
    cfg = load_species_config("maple", species_dir=SPECIES_DIR)
    assert cfg.species == "maple"


def test_fr18_species_config_accepts_a_null_clearance(tmp_path):
    path = tmp_path / "maple.yaml"
    path.write_text(yaml.safe_dump({"species": "maple", "clearance_mm": None}))
    cfg = load_species_config("maple", species_dir=tmp_path)
    assert cfg.clearance_mm is None


def test_fr18_species_config_accepts_a_measured_clearance(tmp_path):
    path = tmp_path / "maple.yaml"
    path.write_text(yaml.safe_dump({"species": "maple", "clearance_mm": 0.15}))
    cfg = load_species_config("maple", species_dir=tmp_path)
    assert cfg.clearance_mm == pytest.approx(0.15)


def test_fr18_species_config_rejects_unknown_keys(tmp_path):
    path = tmp_path / "maple.yaml"
    path.write_text(yaml.safe_dump({"species": "maple", "claerance_mm": 0.15}))  # typo
    with pytest.raises(ValidationError):
        load_species_config("maple", species_dir=tmp_path)


def test_fr23_merge_gap_defaults_to_half_a_millimeter():
    assert Tiers().merge_gap_mm == 0.5


def test_fr23_negative_merge_gap_is_rejected():
    with pytest.raises(ValidationError):
        Tiers(merge_gap_mm=-0.1)


def test_fr28_focus_names_the_kit_and_defaults_the_rim(tmp_path, example_data):
    assert load_config(EXAMPLE).campus.kit_name == "example-university"
    example_data["campus"]["focus"] = {"name": "core", "bbox": [-79.998, 35.002, -79.993, 35.006]}
    cfg = load_config(_write(tmp_path, example_data))
    assert cfg.campus.kit_name == "example-university-core"
    assert cfg.campus.focus.rim_mm == 10.0


@pytest.mark.parametrize(
    "bbox, message",
    [
        ([-80.1, 35.002, -79.993, 35.006], "inside campus.bbox"),
        ([-79.993, 35.002, -79.998, 35.006], "west < east"),
    ],
)
def test_fr28_rejects_a_focus_outside_the_campus_or_inverted(tmp_path, example_data, bbox, message):
    example_data["campus"]["focus"] = {"name": "core", "bbox": bbox}
    with pytest.raises(ValidationError, match=message):
        load_config(_write(tmp_path, example_data))


def test_fr28_unc_core_shares_the_campus_data_but_not_its_outputs():
    configs = EXAMPLE.parent
    core = load_config(configs / "unc-charlotte-core.yaml").campus
    whole = load_config(configs / "unc-charlotte.yaml").campus
    assert (core.name, core.bbox, core.lidar_project) == (
        whole.name,
        whole.bbox,
        whole.lidar_project,
    )
    assert core.kit_name != whole.kit_name


@pytest.mark.parametrize("height", [0, -3, float("nan"), float("inf")])
def test_fr05_rejects_impossible_height_overrides(tmp_path, example_data, height):
    example_data["heights"]["overrides"] = {"Old Main": height}
    with pytest.raises(ValidationError):
        load_config(_write(tmp_path, example_data))


def test_fr01_rejects_the_ml_roof_engine_until_it_exists(tmp_path, example_data):
    example_data["roofs"]["engine"] = "ml"
    with pytest.raises(ValidationError, match="isn't built yet"):
        load_config(_write(tmp_path, example_data))


def test_fr17_unknown_species_names_the_known_ones(tmp_path):
    (tmp_path / "oak.yaml").write_text("species: oak")
    with pytest.raises(UnknownSpeciesError, match="known woods: oak"):
        load_species_config("teak", tmp_path)
