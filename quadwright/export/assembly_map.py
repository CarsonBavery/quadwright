"""A printable map of which part goes where on the base (FR-35).

Page 1 is the base from above with every part's outline numbered. The
pages after it list the parts: their size, to tell similar ones apart,
and the buildings in each. Part 12 on the map is parts/part-0012.stl.
"""

from __future__ import annotations

import textwrap
from collections.abc import Mapping, Sequence
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # headless: this runs from the CLI, never a GUI session
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure
from matplotlib.patheffects import withStroke
from shapely.affinity import translate
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry
from shapely.ops import polylabel, unary_union

from quadwright.model import Kit, Part

_LETTER_IN = (11.0, 8.5)
_NUMBER_PT = 7
_LINES_PER_PAGE = 46
_NAMES_WIDTH = 74  # characters, so a long list of buildings wraps


def write_assembly_map(
    kit: Kit, names: Mapping[str, str | None], out_path: str | Path, credit: str
) -> Path:
    """Write the map and part list as a PDF. `names` maps osm_id to building name."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Matplotlib stamps the time into a PDF. Leaving it out means the same
    # kit always gives the same file (FR-27).
    metadata = {"Title": f"{kit.campus} assembly map", "Subject": credit, "CreationDate": None}
    with PdfPages(out_path, metadata=metadata) as pdf:
        figures = [_map_page(kit, credit), *_list_pages(kit, part_list(kit, names), credit)]
        for figure in figures:
            pdf.savefig(figure)
            plt.close(figure)
    return out_path


def part_number(part: Part) -> str:
    """The short number for a part: part-0012 is 12."""
    return str(int(part.id.rsplit("-", 1)[-1]))


def part_list(kit: Kit, names: Mapping[str, str | None]) -> list[str]:
    """One entry per part, wrapped onto more lines where it holds many buildings."""
    entries: list[str] = []
    for part in kit.parts:
        width, depth = part.footprint_local.bounds[2:]
        size = f"{width:.1f} x {depth:.1f} x {part.height_mm:.1f}"
        wrapped = textwrap.wrap(_describe(part.building_ids, names), _NAMES_WIDTH)
        first = f"{part_number(part):>4}  {size:<21}  {wrapped[0]}"
        entries.append("\n".join([first, *(" " * 29 + more for more in wrapped[1:])]))
    return entries


def _describe(building_ids: Sequence[str], names: Mapping[str, str | None]) -> str:
    """The buildings' names; OSM ids only where there is no name to go by."""
    # One building can be several outlines in OSM, all with the same name.
    named = list(dict.fromkeys(name for i in building_ids if (name := names.get(i))))
    unnamed = [i for i in building_ids if not names.get(i)]
    if not named:
        return f"unnamed ({', '.join(unnamed)})"
    return ", ".join(named) + (f", and {len(unnamed)} unnamed" if unnamed else "")


def _map_page(kit: Kit, credit: str) -> Figure:
    min_x, min_y, max_x, max_y = kit.base_plate.bounds
    width_mm, depth_mm = max_x - min_x, max_y - min_y
    # Turn the page rather than shrink a tall base to fit a wide one.
    size = _LETTER_IN if width_mm >= depth_mm else _LETTER_IN[::-1]
    fig = plt.figure(figsize=size)
    ax = fig.add_axes((0.03, 0.07, 0.94, 0.85))
    ax.fill(*kit.base_plate.exterior.xy, facecolor="#e4d9cf", edgecolor="#5c4033", linewidth=1)
    ax.set_aspect("equal")
    ax.autoscale_view()
    ax.apply_aspect()  # settles the scale now, which the numbers' placing depends on
    (x0, _), (x1, _) = ax.transData.transform([(0, 0), (1, 0)])
    points_per_mm = (x1 - x0) * 72 / fig.dpi  # 72 points to the inch, as in font sizes
    footprints = [translate(p.footprint_local, *p.position_on_base) for p in kit.parts]
    for part, footprint in zip(kit.parts, footprints, strict=True):
        others = unary_union([f for f in footprints if f is not footprint])
        spot = number_spot(footprint, part_number(part), others, _NUMBER_PT / points_per_mm)
        _draw_part(ax, footprint, part_number(part), spot)
    ax.set_axis_off()
    # Buildings are drawn in UTM, whose north is up (to within a degree or so).
    ax.annotate(
        "N",
        xy=(0.985, 0.99),
        xytext=(0.985, 0.91),
        xycoords="axes fraction",
        ha="center",
        va="center",
        arrowprops={"arrowstyle": "->"},
    )
    fig.suptitle(
        f"{kit.campus}: {len(kit.parts)} parts on a {width_mm:.0f} x {depth_mm:.0f} mm base, "
        "seen from above",
        fontsize=11,
    )
    fig.text(0.03, 0.025, credit, fontsize=6)
    return fig


def number_spot(
    footprint: BaseGeometry, number: str, others: BaseGeometry, text_mm: float
) -> tuple[float, float]:
    """Where to center a part's number, printed `text_mm` tall: on the part if it's big enough.

    Otherwise it would hide the part, so it goes beside it, on the first
    side with no other part in the way.
    """
    pieces = getattr(footprint, "geoms", [footprint])
    # The spot farthest from any wall, so the number lands on wood even in
    # an L or around a courtyard.
    middle = polylabel(max(pieces, key=lambda piece: piece.area), tolerance=0.1)
    min_x, min_y, max_x, max_y = footprint.bounds
    if max(max_x - min_x, max_y - min_y) >= 2 * text_mm:
        return middle.x, middle.y

    half_width = len(number) * 0.35 * text_mm  # a bold digit is about 0.7 as wide as tall
    away_x, away_y = half_width + 0.3 * text_mm, 0.8 * text_mm
    center_x, center_y = (min_x + max_x) / 2, (min_y + max_y) / 2
    sides = [
        (max_x + away_x, center_y),
        (min_x - away_x, center_y),
        (center_x, max_y + away_y),
        (center_x, min_y - away_y),
    ]
    for x, y in sides:
        text = box(x - half_width, y - text_mm / 2, x + half_width, y + text_mm / 2)
        if not text.intersects(others):
            return x, y
    return middle.x, middle.y


def _draw_part(ax, footprint: BaseGeometry, number: str, spot: tuple[float, float]) -> None:
    for piece in getattr(footprint, "geoms", [footprint]):
        ax.fill(*piece.exterior.xy, facecolor="#fdf6e6", edgecolor="black", linewidth=0.5)
        for courtyard in piece.interiors:
            ax.fill(*courtyard.xy, facecolor="#e4d9cf", edgecolor="black", linewidth=0.5)
    ax.text(
        *spot,
        number,
        ha="center",
        va="center",
        fontsize=_NUMBER_PT,
        fontweight="bold",
        # A white edge keeps it readable where it crosses the outline of a narrow part.
        path_effects=[withStroke(linewidth=1.5, foreground="white")],
    )


def _list_pages(kit: Kit, entries: list[str], credit: str) -> list[Figure]:
    pages: list[list[str]] = [[]]
    for entry in entries:  # an entry is never split over two pages
        if sum(e.count("\n") + 1 for e in [*pages[-1], entry]) > _LINES_PER_PAGE and pages[-1]:
            pages.append([])
        pages[-1].append(entry)
    figures = []
    for number, page in enumerate(pages, start=1):
        fig = plt.figure(figsize=_LETTER_IN)
        fig.text(0.05, 0.94, f"{kit.campus}: parts, page {number} of {len(pages)}", fontsize=11)
        header = f"{'Part':>4}  {'Size without tenon mm':<21}  Buildings"
        fig.text(0.05, 0.91, "\n".join([header, *page]), va="top", family="monospace", fontsize=8.5)
        fig.text(0.05, 0.025, credit, fontsize=6)
        figures.append(fig)
    return figures
