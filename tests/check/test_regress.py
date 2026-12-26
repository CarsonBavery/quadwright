"""FR-27: rebuilding real campuses and noticing when one gets worse."""

import json
import shutil
from pathlib import Path

import pytest
from shapely.geometry import box

from quadwright.check import regress
from quadwright.check.rules import Finding
from quadwright.model import Kit, Part, Tier

EXAMPLE = Path(__file__).parents[2] / "configs" / "campuses" / "example-university.yaml"
FIXTURE = Path(__file__).parents[1] / "fixtures" / "sample_buildings.geojson"
GOOD = {"buildings": 20, "parts": 10, "errors": 0, "warnings": 3, "stock_mm": 23.0}


def test_fr27_measures_a_kit():
    parts = [Part("part-0000", ("way/1", "way/2"), box(0, 0, 9, 9), 5.0, Tier.MERGE, (0.0, 0.0))]
    kit = Kit("example-university", box(0, 0, 50, 50), parts, report={"base_stock_mm": 31.5})
    findings = [Finding("a", "error", "x"), Finding("b", "warning", "y")]
    numbers = regress.measure(kit, findings)
    assert numbers == {"buildings": 2, "parts": 1, "errors": 1, "warnings": 1, "stock_mm": 31.5}


@pytest.mark.parametrize(
    "change, worse",
    [
        ({}, False),
        ({"buildings": 19}, True),
        ({"buildings": 21}, False),
        ({"errors": 1}, True),
        ({"warnings": 1}, False),
        ({"parts": 5, "stock_mm": 40.0}, False),  # different, but not better or worse
    ],
)
def test_fr27_knows_which_changes_are_worse(change, worse):
    lines, any_worse = regress.compare(GOOD, GOOD | change)
    assert any_worse == worse
    assert sum("was" in line for line in lines) == len(change)


def test_fr27_an_error_turning_into_a_warning_is_not_worse():
    before = GOOD | {"errors": 2}
    assert not regress.compare(before, GOOD | {"warnings": 5})[1]
    assert regress.compare(before, before | {"warnings": 5})[1]


def test_fr27_first_run_has_nothing_to_compare_with():
    lines, any_worse = regress.compare(None, GOOD)
    assert not any_worse
    assert not any("was" in line for line in lines)


def test_fr27_a_worse_kit_keeps_failing_until_accepted(tmp_path, monkeypatch):
    baseline = tmp_path / "data" / "regress.json"
    results = {"now": GOOD}
    monkeypatch.setattr(regress, "rebuild", lambda _path: results["now"])
    assert regress.run([EXAMPLE], baseline, accept=False)

    results["now"] = GOOD | {"buildings": 12}
    assert not regress.run([EXAMPLE], baseline, accept=False)
    assert not regress.run([EXAMPLE], baseline, accept=False)
    assert regress.run([EXAMPLE], baseline, accept=True)
    assert regress.run([EXAMPLE], baseline, accept=False)


def test_fr27_a_failed_build_is_reported_and_keeps_its_old_numbers(tmp_path, monkeypatch, capsys):
    baseline = tmp_path / "regress.json"
    baseline.write_text(json.dumps({"example-university": GOOD}))

    def fail(_path):
        raise RuntimeError("no clearance")

    monkeypatch.setattr(regress, "rebuild", fail)
    assert not regress.run([EXAMPLE], baseline, accept=True)
    assert "no clearance" in capsys.readouterr().out
    assert json.loads(baseline.read_text()) == {"example-university": GOOD}


def test_fr27_rebuilds_only_campuses_with_data(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    configs = tmp_path / "configs" / "campuses"
    configs.mkdir(parents=True)
    shutil.copy(EXAMPLE, configs)
    assert regress.main([]) == 1  # nothing downloaded yet
    assert "quadwright fetch" in capsys.readouterr().out

    raw = tmp_path / "data" / "raw" / "example-university"
    raw.mkdir(parents=True)
    shutil.copy(FIXTURE, raw / "buildings.geojson")
    assert regress.cached_configs(configs, tmp_path / "data" / "raw") == [configs / EXAMPLE.name]
    species = tmp_path / "configs" / "species"
    species.mkdir()
    (species / "maple.yaml").write_text("species: maple\nclearance_mm: 0.15\n")
    assert regress.main([]) == 0  # a real build, in its own process
    saved = json.loads((tmp_path / regress.BASELINE_PATH).read_text())
    assert saved["example-university"]["buildings"] == 2
