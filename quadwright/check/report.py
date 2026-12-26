"""Turn check findings into check_report.txt (M15, FR-26)."""

from __future__ import annotations

from collections import defaultdict

from quadwright.check.rules import Finding
from quadwright.model import Kit


def summarize(kit: Kit, findings: list[Finding]) -> str:
    """One line for the terminal: how many parts are error-free, and the totals."""
    errors = [f for f in findings if f.severity == "error"]
    failing = {f.part_id for f in errors if f.part_id is not None}
    return (
        f"{len(kit.parts) - len(failing)} of {len(kit.parts)} parts pass, "
        f"{len(errors)} error(s), {len(findings) - len(errors)} warning(s)"
    )


def build_check_report(kit: Kit, findings: list[Finding]) -> str:
    """Counts per rule first (the overview), then every finding under its rule."""
    lines = [f"Kit check: {kit.campus}", summarize(kit, findings), ""]
    by_rule: dict[tuple[str, str], list[Finding]] = defaultdict(list)
    for finding in findings:
        by_rule[(finding.severity, finding.rule)].append(finding)

    # "error" sorts before "warning"; within each, the most common rule first.
    ordered = sorted(by_rule.items(), key=lambda item: (item[0][0], -len(item[1]), item[0][1]))
    lines.extend(f"  {sev:<8} {rule:<18} {len(group):>4}" for (sev, rule), group in ordered)
    for (severity, rule), group in ordered:
        lines.extend(["", f"{rule} ({severity}):"])
        lines.extend(f"  {f.part_id or 'whole kit'}: {f.message}" for f in group)
    return "\n".join(lines) + "\n"
