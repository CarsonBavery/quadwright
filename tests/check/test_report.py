"""FR-26: check_report.txt."""

from shapely.geometry import box

from quadwright.check.report import build_check_report, summarize
from quadwright.check.rules import Finding
from quadwright.model import Kit, Part, Tier

KIT = Kit(
    "test",
    box(0, 0, 50, 50),
    [Part(f"part-000{i}", (), box(0, 0, 5, 5), 5.0, Tier.BLOCK, (0.0, 0.0)) for i in range(3)],
)
FINDINGS = [
    Finding("thin-wall", "warning", "close", "part-0000"),
    Finding("off-base", "error", "hangs over", "part-0001"),
    Finding("tenon-doesnt-fit", "error", "clash", "part-0001"),
    Finding("no-pockets", "error", "no pockets"),
]


def test_fr26_summary_counts_a_part_once_and_ignores_warnings():
    assert summarize(KIT, FINDINGS) == "2 of 3 parts pass, 3 error(s), 1 warning(s)"


def test_fr26_report_lists_errors_before_warnings():
    text = build_check_report(KIT, FINDINGS)
    assert "part-0001: hangs over" in text
    assert "whole kit: no pockets" in text
    assert text.index("off-base (error)") < text.index("thin-wall (warning)")
