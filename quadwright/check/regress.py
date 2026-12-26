"""Rebuild every campus with downloaded data and say what got worse (M20, FR-27).

Tests run on small made-up shapes. Real campuses are messier, and a change
that helps one can quietly drop buildings from another. This compares each
kit's numbers with the ones saved last time.

Run it with scripts/regress.sh or scripts/regress.ps1. It isn't in CI,
which has no campus data to build from.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from quadwright.check.rules import Finding, check_kit
from quadwright.config import CampusConfig, load_config
from quadwright.export.kit import load_kit
from quadwright.model import Kit

BASELINE_PATH = Path("data/regress.json")

# For each number kept, whether more of it is better (True), worse (False),
# or neither (None): fewer parts can just mean two buildings now share one.
METRICS: dict[str, bool | None] = {
    "buildings": True,
    "parts": None,
    "errors": False,
    "warnings": False,
    "stock_mm": None,
}

Numbers = dict[str, float]


def cached_configs(config_dir: Path, data_dir: Path) -> list[Path]:
    """The campus configs whose map data has been downloaded."""
    return [
        path
        for path in sorted(config_dir.glob("*.yaml"))
        if (data_dir / load_config(path).campus.name / "buildings.geojson").exists()
    ]


def measure(kit: Kit, findings: list[Finding]) -> Numbers:
    """The numbers in METRICS for one built kit."""
    errors = sum(f.severity == "error" for f in findings)
    return {
        "buildings": sum(len(part.building_ids) for part in kit.parts),
        "parts": len(kit.parts),
        "errors": errors,
        "warnings": len(findings) - errors,
        "stock_mm": kit.report.get("base_stock_mm", 0.0),
    }


def compare(before: Numbers | None, now: Numbers) -> tuple[list[str], bool]:
    """A line per number, with what it was if that changed, and whether any got worse.

    More warnings don't count against a kit that has fewer errors: a part
    that couldn't be made and now only looks doubtful is progress.
    """
    lines, any_worse = [], False
    fewer_errors = before is not None and now["errors"] < before.get("errors", 0)
    for name, more_is_better in METRICS.items():
        new = now[name]
        old = new if before is None else before.get(name, new)
        note = ""
        if new != old:
            better = (new > old) == more_is_better
            neutral = more_is_better is None or (name == "warnings" and fewer_errors and not better)
            any_worse |= not neutral and not better
            verdict = "" if neutral else (", better" if better else ", WORSE")
            note = f"  (was {old:g}{verdict})"
        lines.append(f"  {name:<10} {new:>6g}{note}")
    return lines, any_worse


def rebuild(config_path: Path) -> Numbers:
    """Build one campus as `quadwright build` would, into its usual folders, and measure it."""
    # In a process of its own, so one campus's memory is freed before the next.
    built = subprocess.run(
        [sys.executable, "-m", "quadwright.cli", "build", str(config_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if built.returncode != 0:
        raise RuntimeError((built.stdout + built.stderr).strip())
    name = load_config(config_path).campus.kit_name
    kit = load_kit(Path("data/interim") / name / "kit.json")
    return measure(kit, check_kit(kit, Path("outputs") / name))


def run(config_paths: list[Path], baseline_path: Path, accept: bool) -> bool:
    """Rebuild, print the comparison and save it. True if nothing failed or got worse.

    The saved numbers only move when nothing got worse, so a problem keeps
    showing up until it is fixed or accepted.
    """
    saved: Mapping[str, Numbers] = {}
    if baseline_path.exists():
        saved = json.loads(baseline_path.read_text(encoding="utf-8"))
    updated, all_good = dict(saved), True
    for path in config_paths:
        cfg: CampusConfig = load_config(path)
        name = cfg.campus.kit_name
        try:
            now = rebuild(path)
        except RuntimeError as exc:
            print(f"{name}: BUILD FAILED\n{exc}\n")
            all_good = False
            continue
        lines, worse = compare(saved.get(name), now)
        print("\n".join([name if name in saved else f"{name} (first run)", *lines, ""]))
        all_good &= not worse or accept
        if accept or not worse:
            updated[name] = now
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(json.dumps(updated, indent=2), encoding="utf-8")
    return all_good


def main(argv: list[str] | None = None) -> int:
    """Command line entry. Returns the exit code: 1 if a campus failed or got worse."""
    parser = argparse.ArgumentParser(description="Rebuild every downloaded campus and compare.")
    parser.add_argument("--accept", action="store_true", help="save the numbers even if worse")
    args = parser.parse_args(argv)
    config_paths = cached_configs(Path("configs/campuses"), Path("data/raw"))
    if not config_paths:
        print("No campus data yet. Run first: quadwright fetch configs/campuses/<campus>.yaml")
        return 1
    if run(config_paths, BASELINE_PATH, args.accept):
        return 0
    print("Something failed or got worse. If it's meant to, run again with --accept.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
