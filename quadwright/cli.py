"""Command-line interface. Run `quadwright --help` to see every command."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from statistics import median
from typing import Any

import trimesh
import typer
from pydantic import ValidationError
from shapely.geometry import Polygon

from quadwright import __version__
from quadwright.check.report import build_check_report, summarize
from quadwright.check.rules import check_kit
from quadwright.config import CampusConfig, load_config, load_species_config
from quadwright.export.kit import KitVersionError, load_kit, write_kit
from quadwright.export.scene import build_campus_scene, place_buildings, write_glb
from quadwright.fab.coupon import DEFAULT_TOOL_DIAMETER_MM, build_coupon, build_manifest
from quadwright.fab.testpiece import build_cut_sheet, build_test_piece
from quadwright.geo.footprints import (
    campus_bbox_local,
    focus_area_local,
    load_buildings,
    load_campus_boundary,
)
from quadwright.geo.render import (
    render_footprints,
    render_heightmap,
    render_layout,
    render_model,
)
from quadwright.joinery.cut import (
    DOWEL_DIAMETER_MM,
    POCKET_DEPTH_MM,
    cut_pockets,
    part_mesh,
)
from quadwright.joinery.seating import seat_parts
from quadwright.joinery.tenons import MissingClearanceError
from quadwright.mesh.extrude import (
    BASE_PLATE_THICKNESS_MM,
    base_stock_mm,
    build_base_plate,
)
from quadwright.mesh.scale import (
    compute_scale_mm_per_m,
    resolvable_m,
    scale_buildings,
    to_model_mm,
)
from quadwright.mesh.terrain import (
    FlatGround,
    GroundHeightLookup,
    GroundSurface,
    build_terrain_plate,
    clip_to_outline,
)
from quadwright.model import Building, FabSpec, Kit
from quadwright.parts.district import District, select_district
from quadwright.parts.merge import build_parts, too_narrow
from quadwright.parts.report import build_tier_report
from quadwright.parts.sheets import build_setup_sheets
from quadwright.resolve.lidar_heights import apply_lidar_heights, measure_building_heights
from quadwright.resolve.terrain import HeightGrid, build_height_grid, ignore_ground_outside
from quadwright.sources.lidar import (
    IncompleteLidarError,
    cached_lidar_tiles,
    fetch_campus_lidar,
)
from quadwright.sources.osm import fetch_buildings, fetch_campus_boundary

app = typer.Typer(help="Quadwright: wooden campus kits from open map data.", no_args_is_help=True)

ConfigArg = typer.Argument(..., exists=True, dir_okay=False, help="Campus YAML file")


@app.command()
def version() -> None:
    """Print the installed Quadwright version."""
    typer.echo(__version__)


@app.command()
def validate(config: Path = ConfigArg) -> None:
    """Check a campus config against the schema (FR-01)."""
    try:
        cfg = load_config(config)
    except (ValidationError, ValueError) as exc:
        typer.secho(f"INVALID: {config}", fg=typer.colors.RED, err=True)
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    size = (
        f"{cfg.scale.target_size_mm[0]:g} x {cfg.scale.target_size_mm[1]:g} mm"
        if cfg.scale.target_size_mm
        else f"1:{cfg.scale.ratio:g}"
    )
    typer.secho(f"OK: {cfg.campus.name}", fg=typer.colors.GREEN)
    typer.echo(f"  scale: {size}, vertical x{cfg.scale.vertical_exaggeration:g}")
    typer.echo(f"  tool: {cfg.tool.diameter_mm:g} mm {cfg.tool.type}")
    typer.echo(f"  woods: {cfg.materials.base} base, {cfg.materials.buildings} parts")


def _planned(week: int) -> None:
    typer.secho(f"Not built yet: planned for week {week} (see the handbook).", fg="yellow")
    raise typer.Exit(code=2)


@app.command()
def fetch(config: Path = ConfigArg) -> None:
    """Download and cache OSM buildings, the campus boundary, and LIDAR (FR-02, FR-09, FR-10)."""
    cfg = load_config(config)
    path = fetch_buildings(cfg.campus)
    typer.secho(f"Cached: {path}", fg=typer.colors.GREEN)

    boundary_path = fetch_campus_boundary(cfg.campus)
    if boundary_path is not None:
        typer.secho(f"Cached: {boundary_path}", fg=typer.colors.GREEN)

    lidar_paths = fetch_campus_lidar(cfg.campus)
    if lidar_paths:
        typer.secho(
            f"Cached: {len(lidar_paths)} LIDAR tile(s) in {lidar_paths[0].parent}",
            fg=typer.colors.GREEN,
        )


def _load_campus_buildings(cfg: CampusConfig, config_path: Path) -> list[Building]:
    """Load cached buildings for a campus, filtered to its boundary if one was fetched."""
    raw_path = Path("data/raw") / cfg.campus.name / "buildings.geojson"
    if not raw_path.exists():
        typer.secho(f"No cached data for {cfg.campus.name}.", fg=typer.colors.RED, err=True)
        typer.echo(f"Run first: quadwright fetch {config_path}", err=True)
        raise typer.Exit(code=1)

    boundary_path = Path("data/raw") / cfg.campus.name / "boundary.geojson"
    boundary = load_campus_boundary(boundary_path) if boundary_path.exists() else None
    buildings = load_buildings(
        raw_path, cfg.campus.bbox, cfg.heights, boundary, cfg.campus.include_outside_boundary
    )

    # FR-20: replace estimated heights with measured ones when LIDAR is
    # cached. Silently skipped otherwise -- `build` already warns where
    # missing LIDAR matters, and a campus without a lidar_project is valid.
    lidar_paths = _cached_lidar_paths(cfg)
    if lidar_paths:
        measured = measure_building_heights(lidar_paths, buildings, cfg.campus.bbox)
        buildings = apply_lidar_heights(buildings, measured)
    return buildings


def _cached_lidar_paths(cfg: CampusConfig) -> list[Path]:
    """The campus's cached LIDAR tiles, or [] if it has no lidar_project or none are fetched.

    Exits with a hint when a fetch was cut short (FR-10): a partial tile
    set would build terrain and heights that look fine and are wrong.
    """
    if not cfg.campus.lidar_project:
        return []
    try:
        return cached_lidar_tiles(Path("data/raw") / cfg.campus.name / "lidar")
    except IncompleteLidarError as exc:
        typer.secho(f"{cfg.campus.name}: {exc}.", fg=typer.colors.RED, err=True)
        typer.echo("Run `quadwright fetch` again -- it resumes, keeping cached tiles.", err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def preview(config: Path = ConfigArg) -> None:
    """Draw a 2D map of building footprints (FR-03, FR-04, FR-05, FR-09). Tiers come later."""
    cfg = load_config(config)
    buildings = _load_campus_buildings(cfg, config)
    out_path = Path("outputs") / cfg.campus.name / "footprints.png"
    render_footprints(buildings, out_path)
    typer.secho(f"Wrote {out_path} ({len(buildings)} buildings)", fg=typer.colors.GREEN)


@app.command()
def audit(config: Path = ConfigArg) -> None:
    """Report what a kit can show at its scale, and how good its height data is.

    (FR-11, FR-28.) Roof auditing isn't here yet -- roof shape resolution
    doesn't exist yet either (every building is still a flat-topped box).
    """
    cfg = load_config(config)
    layout = _lay_out(cfg, _load_campus_buildings(cfg, config))
    buildings = layout.buildings
    _report_detail(cfg, layout)

    by_source = Counter(b.height_source for b in buildings)
    typer.echo(f"Height sources ({len(buildings)} buildings):")
    for source in ("tag", "levels", "override", "lidar", "default"):
        count = by_source.get(source, 0)
        if count:
            typer.echo(f"  {source:<10} {count:>4}  ({100 * count / len(buildings):.1f}%)")

    defaulted_named = sorted(
        b.name for b in buildings if b.height_source == "default" and b.name is not None
    )
    if defaulted_named:
        typer.echo()
        typer.echo(
            f"Named buildings with a defaulted height ({len(defaulted_named)}) -- "
            "add a heights.overrides entry if you know the real value:"
        )
        for name in defaulted_named:
            typer.echo(f"  {name}")


def _report_detail(cfg: CampusConfig, layout: District) -> None:
    """Say what is too small to cut, so nobody has to find out from a finished build."""
    bit_mm, scale_mm_per_m = cfg.tool.diameter_mm, layout.scale_mm_per_m
    origin_m = (layout.outline_m.bounds[0], layout.outline_m.bounds[1])
    footprints_mm, heights_mm = scale_buildings(
        layout.buildings, origin_m, scale_mm_per_m, cfg.scale.vertical_exaggeration
    )
    typer.echo(f"Detail at 1:{1000 / scale_mm_per_m:.0f} with a {bit_mm:g} mm bit:")
    typer.echo(
        f"  narrowest gap or building it can cut: {resolvable_m(scale_mm_per_m, bit_mm):.1f} m"
    )
    narrow = too_narrow(layout.buildings, footprints_mm, bit_mm, cfg.tiers)
    typer.echo(f"  buildings too narrow to mill:         {len(narrow)} of {len(layout.buildings)}")
    if heights_mm:
        typer.echo(f"  typical building height:              {median(heights_mm.values()):.1f} mm")
    if cfg.campus.focus is not None:
        typer.echo(f"  left out of the district:             {len(layout.left_out)}")
    typer.echo()


@app.command()
def build(config: Path = ConfigArg) -> None:
    """Write the campus config's requested `outputs:`.

    (FR-06, FR-07, FR-09, FR-10, FR-12, FR-15, FR-16, FR-18, FR-19, FR-20, FR-21.)

    part_stl: merged, tiered part STLs, block-local (ADR-0003), each with
    its integral tenon/dowel boss unioned on (FR-19). base_stl: a
    contoured terrain block when campus.lidar_project is set and cached
    (run `fetch` first), a flat slab with matching pockets cut in
    otherwise. On terrain each part gets a flat landing pad cut into the
    ground, with its pocket below that (FR-24). tier_report: a parts-by-tier summary (FR-12).
    heightmap: a colorized PNG of the elevation grid -- only possible
    when campus.lidar_project is set (prints a warning and skips
    otherwise, rather than failing the whole build). setup_sheets: a
    per-part machining checklist, from each part's tier-derived Setups
    (FR-16) -- the plan, not yet rendered per-setup drawings.
    model_glb / model_png: the assembled campus -- base plus every
    building at its own position, height, and ground level (FR-21) -- as
    a 3D file at real physical size, and as a rendered picture.
    data/interim/<campus>/kit.json (FR-13) always gets written -- it's
    the pipeline's own contract, not a user-selectable output.

    Each part's Joint (tenon or dowel fallback, FR-18) needs that species'
    measured clearance_mm from configs/species/<species>.yaml -- run
    `quadwright coupon` first if it's still null.
    """
    cfg = load_config(config)
    buildings = _load_campus_buildings(cfg, config)
    layout = _lay_out(cfg, buildings)
    buildings, left_out, neighbors = layout.buildings, layout.left_out, layout.neighbors
    base_outline_m, scale_mm_per_m = layout.outline_m, layout.scale_mm_per_m
    if cfg.campus.focus is not None:
        typer.echo(f"District {cfg.campus.focus.name}: 1:{1000 / scale_mm_per_m:.0f}")
        for missing, why in (
            (left_out, "too small to mill, or too far from the rest"),
            (neighbors, "just outside the district, so the base covers part of their site"),
        ):
            if missing:
                names = ", ".join(b.name or b.osm_id for b in missing)
                typer.secho(
                    f"Not in the kit, {why} ({len(missing)}): {names}", fg=typer.colors.YELLOW
                )
    origin_m = (base_outline_m.bounds[0], base_outline_m.bounds[1])

    footprints_mm, heights_mm = scale_buildings(
        buildings, origin_m, scale_mm_per_m, cfg.scale.vertical_exaggeration
    )
    species_cfg = load_species_config(cfg.materials.buildings)
    try:
        parts = build_parts(
            buildings,
            footprints_mm,
            heights_mm,
            cfg.tool.diameter_mm,
            cfg.tiers,
            cfg.materials.buildings,
            species_cfg.clearance_mm,
        )
    except MissingClearanceError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    # FR-23: build_parts leaves out any group narrower than the tool, so a
    # building in no part's building_ids was dropped. Keep them out of the
    # 3D model too (it should show the kit), and name them in the reports.
    in_kit = {osm_id for part in parts for osm_id in part.building_ids}
    skipped = [b for b in buildings if b.osm_id not in in_kit]
    kit_buildings = [b for b in buildings if b.osm_id in in_kit]
    if skipped:
        typer.secho(
            f"Skipped {len(skipped)} building(s) narrower than the "
            f"{cfg.tool.diameter_mm:g} mm tool (listed in tier_report / kit.json).",
            fg=typer.colors.YELLOW,
        )

    out_dir = Path("outputs") / cfg.campus.kit_name

    wants_model = "model_glb" in cfg.outputs or "model_png" in cfg.outputs
    needs_base = "base_stl" in cfg.outputs or wants_model
    # Needed whatever the outputs are: the ground decides how high each part
    # sits, and a part that steps down a slope is milled taller (FR-24).
    terrain_grid: HeightGrid | None = None
    ground: GroundSurface = FlatGround(BASE_PLATE_THICKNESS_MM)
    if cfg.campus.lidar_project:
        terrain_grid = _load_terrain_grid(cfg, scale_mm_per_m, base_outline_m)
        ground = GroundHeightLookup(
            terrain_grid,
            scale_mm_per_m,
            cfg.scale.vertical_exaggeration,
            BASE_PLATE_THICKNESS_MM,
        )
    parts = seat_parts(parts, ground, cfg.tool.diameter_mm)

    if "part_stl" in cfg.outputs:
        parts_dir = out_dir / "parts"
        parts_dir.mkdir(parents=True, exist_ok=True)
        for part in parts:
            part_mesh(part).export(parts_dir / f"{part.id}.stl")
        typer.secho(f"Wrote {len(parts)} part STL(s) to {parts_dir}", fg=typer.colors.GREEN)

    report: dict[str, Any] = {
        "building_count": len(buildings),
        "part_count": len(parts),
        "skipped_buildings": [{"osm_id": b.osm_id, "name": b.name} for b in skipped],
        "left_out_buildings": [{"osm_id": b.osm_id, "name": b.name} for b in left_out],
        "neighbor_buildings": [{"osm_id": b.osm_id, "name": b.name} for b in neighbors],
    }
    base_mesh: trimesh.Trimesh | None = None
    if needs_base:
        base_mesh = _build_base(cfg, base_outline_m, origin_m, scale_mm_per_m, terrain_grid)
        # FR-22: the blank this campus's base must be cut from -- the 23mm
        # minimum floor plus however much the topography rises above it.
        # Measured before cutting, since a pad can remove the highest point.
        stock_mm = base_stock_mm(base_mesh)
        base_mesh = cut_pockets(base_mesh, parts)
        report["base_floor_mm"] = BASE_PLATE_THICKNESS_MM
        report["base_stock_mm"] = round(stock_mm, 2)
        typer.echo(
            f"Base stock: {stock_mm:.1f} mm ({BASE_PLATE_THICKNESS_MM:g} mm floor + "
            f"{stock_mm - BASE_PLATE_THICKNESS_MM:.1f} mm of terrain relief)"
        )
        # How far down beside a building the bit has to reach. Worth knowing
        # before cutting: every bit has a limited cutting length.
        deepest_mm = max(
            (
                ground.max_height_under(p.pad_shape, p.position_on_base) - p.seat_mm
                for p in parts
                if p.pad_shape is not None
            ),
            default=0.0,
        )
        report["deepest_pad_mm"] = round(deepest_mm, 2)
        if deepest_mm > 0:
            typer.echo(f"Landing pads: cut up to {deepest_mm:.1f} mm down into the slopes")

    if "base_stl" in cfg.outputs:
        out_dir.mkdir(parents=True, exist_ok=True)
        base_path = out_dir / "base.stl"
        base_mesh.export(base_path)
        typer.secho(f"Wrote {base_path}", fg=typer.colors.GREEN)

    if wants_model:
        placed = place_buildings(kit_buildings, footprints_mm, heights_mm, parts, ground)
        scene = build_campus_scene(base_mesh, placed)
        if "model_glb" in cfg.outputs:
            glb_path = write_glb(scene, out_dir / "model.glb")
            typer.secho(f"Wrote {glb_path}", fg=typer.colors.GREEN)
        if "model_png" in cfg.outputs:
            png_path = out_dir / "model.png"
            title = f"{cfg.campus.kit_name}: {len(kit_buildings)} buildings"
            render_model(scene, png_path, title=title)
            typer.secho(f"Wrote {png_path}", fg=typer.colors.GREEN)

    if "heightmap" in cfg.outputs:
        if terrain_grid is None:
            typer.secho(
                f"heightmap requested but campus.lidar_project isn't set for "
                f"{cfg.campus.name}; skipping.",
                fg="yellow",
            )
        else:
            heightmap_path = out_dir / "heightmap.png"
            render_heightmap(terrain_grid, heightmap_path)
            typer.secho(f"Wrote {heightmap_path}", fg=typer.colors.GREEN)

    if "tier_report" in cfg.outputs:
        out_dir.mkdir(parents=True, exist_ok=True)
        report_path = out_dir / "tier_report.txt"
        report_path.write_text(build_tier_report(parts, skipped), encoding="utf-8")
        typer.secho(f"Wrote {report_path}", fg=typer.colors.GREEN)

    if "setup_sheets" in cfg.outputs:
        out_dir.mkdir(parents=True, exist_ok=True)
        sheets_path = out_dir / "setup_sheets.txt"
        sheets_path.write_text(build_setup_sheets(parts), encoding="utf-8")
        typer.secho(f"Wrote {sheets_path}", fg=typer.colors.GREEN)

    base_outline_mm = to_model_mm(base_outline_m, origin_m, scale_mm_per_m)
    kit = Kit(
        campus=cfg.campus.kit_name,
        base_plate=base_outline_mm,
        parts=parts,
        report=report,
        fab=FabSpec(
            tool_diameter_mm=cfg.tool.diameter_mm,
            tool_type=cfg.tool.type,
            scale_mm_per_m=scale_mm_per_m,
            vertical_exaggeration=cfg.scale.vertical_exaggeration,
            base_floor_mm=BASE_PLATE_THICKNESS_MM,
            pocket_depth_mm=POCKET_DEPTH_MM,
            dowel_diameter_mm=DOWEL_DIAMETER_MM,
        ),
        outputs=tuple(cfg.outputs),
    )
    kit_path = write_kit(kit, _kit_path(cfg))
    typer.secho(f"Wrote {kit_path}", fg=typer.colors.GREEN)

    typer.echo(f"{len(parts)} part(s) from {len(buildings)} building(s).")

    # Report-only for now (FR-26): no real campus passes yet, and failing
    # the build would block the work of fixing that. `quadwright check`
    # does exit non-zero, for scripts that want a gate.
    _run_check(load_kit(kit_path), out_dir)


def _lay_out(cfg: CampusConfig, buildings: list[Building]) -> District:
    """Which buildings are in this kit, its base outline and its scale: a district or the campus."""
    if cfg.campus.focus is not None:
        try:
            return select_district(
                buildings,
                focus_area_local(cfg.campus.focus.bbox, cfg.campus.bbox),
                cfg.scale,
                cfg.campus.focus.rim_mm,
                cfg.tool.diameter_mm,
                cfg.tiers,
            )
        except ValueError as exc:
            typer.secho(f"{cfg.campus.kit_name}: {exc}.", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1) from exc
    outline_m = campus_bbox_local(cfg.campus.bbox)
    min_x_m, min_y_m, max_x_m, max_y_m = outline_m.bounds
    scale_mm_per_m = compute_scale_mm_per_m(cfg.scale, max_x_m - min_x_m, max_y_m - min_y_m)
    return District(buildings, outline_m, scale_mm_per_m, left_out=[], neighbors=[])


def _kit_path(cfg: CampusConfig) -> Path:
    return Path("data/interim") / cfg.campus.kit_name / "kit.json"


def _run_check(kit: Kit, out_dir: Path) -> bool:
    """Check a kit and its STLs, write check_report.txt, and return True if it had no errors."""
    findings = check_kit(kit, out_dir)

    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "check_report.txt"
    report_path.write_text(build_check_report(kit, findings), encoding="utf-8")
    passed = not any(f.severity == "error" for f in findings)
    typer.secho(
        f"Check {'passed' if passed else 'FAILED'}: {summarize(kit, findings)}. See {report_path}",
        fg=typer.colors.GREEN if passed else typer.colors.YELLOW,
    )
    return passed


@app.command()
def check(config: Path = ConfigArg) -> None:
    """Check that the last build could be milled and assembled (FR-26).

    Reads kit.json and the STLs, writes outputs/<campus>/check_report.txt,
    and exits 1 if there are errors. Warnings don't fail it.
    """
    cfg = load_config(config)
    kit = _load_built_kit(cfg, config)
    if not _run_check(kit, Path("outputs") / cfg.campus.kit_name):
        raise typer.Exit(code=1)


def _load_built_kit(cfg: CampusConfig, config: Path) -> Kit:
    """The kit.json the last `build` wrote, or exit with what to run if there isn't one."""
    if not _kit_path(cfg).exists():
        typer.secho(f"No kit built for {cfg.campus.kit_name}.", fg=typer.colors.RED, err=True)
        typer.echo(f"Run first: quadwright build {config}", err=True)
        raise typer.Exit(code=1)
    try:
        return load_kit(_kit_path(cfg))
    except KitVersionError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc


def _load_terrain_grid(
    cfg: CampusConfig, scale_mm_per_m: float, base_outline_m: Polygon
) -> HeightGrid:
    """Load and grid cached LIDAR tiles. Only call this when campus.lidar_project is set."""
    lidar_paths = _cached_lidar_paths(cfg)
    if not lidar_paths:
        typer.secho(f"No cached LIDAR for {cfg.campus.name}.", fg=typer.colors.RED, err=True)
        typer.echo("Run first: quadwright fetch", err=True)
        raise typer.Exit(code=1)

    # A grid cell finer than one tool-diameter (in real-world terms, at
    # this model's scale) buys nothing -- the mill can't resolve it
    # anyway, and it would just bloat the mesh. At unc-charlotte's scale
    # this is ~22m vs. the naive 2m default (a ~100x fewer cells, 322MB
    # -> ~3MB of actual STL).
    cell_size_m = cfg.tool.diameter_mm / scale_mm_per_m
    grid = build_height_grid(lidar_paths, cfg.campus.bbox, cell_size_m, base_outline_m.bounds)
    return ignore_ground_outside(grid, base_outline_m)


def _build_base(
    cfg: CampusConfig,
    base_outline_m: Polygon,
    origin_m: tuple[float, float],
    scale_mm_per_m: float,
    terrain_grid: HeightGrid | None,
) -> trimesh.Trimesh:
    """Build the base plate: a terrain block if a grid was loaded, a flat slab otherwise."""
    base_outline_mm = to_model_mm(base_outline_m, origin_m, scale_mm_per_m)
    if terrain_grid is not None:
        block = build_terrain_plate(
            terrain_grid, scale_mm_per_m, cfg.scale.vertical_exaggeration, BASE_PLATE_THICKNESS_MM
        )
        return clip_to_outline(block, base_outline_mm)

    return build_base_plate(base_outline_mm)


@app.command()
def coupon(
    species: str = typer.Option("maple", help="Wood species"),
    tool_diameter: float = typer.Option(
        DEFAULT_TOOL_DIAMETER_MM, min=0.1, max=19.0, help="Bit you'll cut it with, in mm"
    ),
) -> None:
    """Generate the tolerance-test coupon: a pocket blank and matching test tenons (FR-17).

    Cut both, test-fit each tenon in its pocket, and record the
    clearance that felt snug-but-removable in
    configs/species/<species>.yaml's clearance_mm -- that measured
    value is what M5 Joinery is blocked on.
    """
    _write_coupon(Path("outputs") / "coupon" / species, tool_diameter)


def _write_coupon(out_dir: Path, tool_diameter: float) -> None:
    coupon_result = build_coupon(tool_diameter_mm=tool_diameter)
    out_dir.mkdir(parents=True, exist_ok=True)

    pockets_path = out_dir / "pockets.stl"
    tenons_path = out_dir / "tenons.stl"
    manifest_path = out_dir / "manifest.txt"
    coupon_result.pockets.export(pockets_path)
    coupon_result.tenons.export(tenons_path)
    manifest_path.write_text(build_manifest(coupon_result.clearances_mm), encoding="utf-8")

    typer.secho(f"Wrote {pockets_path}", fg=typer.colors.GREEN)
    typer.secho(f"Wrote {tenons_path}", fg=typer.colors.GREEN)
    typer.secho(f"Wrote {manifest_path}", fg=typer.colors.GREEN)


@app.command()
def testpiece(config: Path = ConfigArg) -> None:
    """Make a small trial cut from a built kit: a few risky parts, a base, a coupon (FR-34).

    Run `build` first. Writes outputs/<campus>-testpiece/, with cut_sheet.txt
    saying what to cut and what to write down afterwards. The base is flat
    even if the kit's own base is terrain.
    """
    cfg = load_config(config)
    try:
        piece = build_test_piece(_load_built_kit(cfg, config))
    except ValueError as exc:
        typer.secho(f"{cfg.campus.kit_name}: {exc}.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    kit = piece.kit

    out_dir = Path("outputs") / kit.campus
    parts_dir = out_dir / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    # A rebuilt campus can pick different parts. This folder gets handed to
    # someone to cut, so clear out parts from an earlier run.
    for old in parts_dir.glob("part-*.stl"):
        old.unlink()
    for part in kit.parts:
        part_mesh(part).export(parts_dir / f"{part.id}.stl")
    base = build_base_plate(kit.base_plate, BASE_PLATE_THICKNESS_MM)
    cut_pockets(base, kit.parts).export(out_dir / "base.stl")
    render_layout(kit, out_dir / "layout.png")
    (out_dir / "cut_sheet.txt").write_text(
        build_cut_sheet(piece, cfg.materials.base), encoding="utf-8"
    )
    write_kit(kit, Path("data/interim") / kit.campus / "kit.json")
    _write_coupon(out_dir / "coupon", cfg.tool.diameter_mm)
    typer.secho(f"Wrote {len(kit.parts)} parts and a base to {out_dir}", fg=typer.colors.GREEN)
    if not _run_check(kit, out_dir):
        raise typer.Exit(code=1)


@app.command()
def jig(blank: str = typer.Option(..., help="Blank size, e.g. 60x40x30")) -> None:
    """Generate the corner-stop jig. [week 7]"""
    _planned(7)


@app.command()
def sheets(config: Path = ConfigArg) -> None:
    """Render per-part setup sheets and the kit summary. [week 8]"""
    _planned(8)


if __name__ == "__main__":
    app()
