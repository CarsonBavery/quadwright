"""Draw previews: building footprints (FR-04), the elevation grid (FR-15), the 3D model (FR-21)."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # headless: this runs from the CLI, never a GUI session
import matplotlib.pyplot as plt
import numpy as np
import trimesh
from shapely.affinity import translate
from shapely.geometry.base import BaseGeometry

from quadwright.export.credits import LIDAR_CREDIT, OSM_CREDIT
from quadwright.geo.raster import rasterize, view_axes
from quadwright.joinery.cut import placed_pocket
from quadwright.model import Building, Kit
from quadwright.resolve.terrain import HeightGrid

_PANEL_PX = (1200, 900)  # width, height of each 3D view in render_model


def render_footprints(buildings: list[Building], out_path: str | Path) -> None:
    """Plot every building footprint (in local meters) and save it as a PNG."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots()
    for building in buildings:
        _add_polygon_patch(ax, building.footprint)
    ax.set_aspect("equal")
    ax.set_xlabel("x (m)")
    ax.set_ylabel("y (m)")
    ax.set_title(f"{len(buildings)} building footprint(s)")
    fig.text(0.01, 0.01, OSM_CREDIT, fontsize=6)
    fig.savefig(out_path)
    plt.close(fig)


def _add_polygon_patch(ax, geom: BaseGeometry) -> None:
    polygons = geom.geoms if geom.geom_type == "MultiPolygon" else [geom]
    for polygon in polygons:
        x, y = polygon.exterior.xy
        ax.fill(x, y, facecolor="tan", edgecolor="black", linewidth=0.5)


def render_layout(kit: Kit, out_path: str | Path) -> None:
    """A top view of the base with every part labeled, for finding which goes where (FR-34)."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    min_x, min_y, max_x, max_y = kit.base_plate.bounds
    fig, ax = plt.subplots(figsize=(10, 10 * (max_y - min_y) / (max_x - min_x) + 1), dpi=150)
    ax.fill(*kit.base_plate.exterior.xy, facecolor="#8a6a52")
    for part in kit.parts:
        x, y = part.position_on_base
        _add_polygon_patch(ax, translate(part.footprint_local, xoff=x, yoff=y))
        pocket = placed_pocket(part)
        for piece in pocket.geoms if pocket.geom_type == "MultiPolygon" else [pocket]:
            ax.plot(*piece.exterior.xy, color="black", linewidth=0.8, linestyle="--")
        # Under the part rather than on it: some parts are only a few mm wide.
        middle_x = x + part.footprint_local.bounds[2] / 2
        ax.annotate(part.id, (middle_x, y - 1.5), ha="center", va="top", color="white")
    ax.set_aspect("equal")
    ax.set_xlabel("mm")
    ax.set_ylabel("mm")
    ax.set_title(f"{kit.campus}, from above (dashed: pocket under the part)")
    fig.text(0.01, 0.01, OSM_CREDIT, fontsize=8)
    fig.savefig(out_path)
    plt.close(fig)


def render_heightmap(grid: HeightGrid, out_path: str | Path) -> None:
    """Plot the campus ground-elevation grid (real LIDAR data) as a colorized PNG."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots()
    # origin="lower": row 0 of the grid is its south edge (grid.origin_m),
    # matching how HeightGrid is built -- imshow's default would flip it.
    image = ax.imshow(grid.heights_m, origin="lower", cmap="terrain", aspect="equal")
    fig.colorbar(image, ax=ax, label="elevation (m)")
    ax.set_xlabel("x (grid cells)")
    ax.set_ylabel("y (grid cells)")
    low, high = grid.heights_m.min(), grid.heights_m.max()
    ax.set_title(f"Elevation: {low:.0f}-{high:.0f}m ({grid.cell_size_m:.1f}m/cell)")
    fig.text(0.01, 0.01, LIDAR_CREDIT, fontsize=6)
    fig.savefig(out_path)
    plt.close(fig)


def render_model(scene: trimesh.Scene, out_path: str | Path, title: str = "") -> None:
    """Render an assembled campus scene (FR-21) as oblique 3D views, saved as a PNG.

    Two panels: the whole kit, and a close-up of the densest part of
    campus (on a real campus the base is mostly lawn and woods, so at
    whole-kit size the buildings are hard to read).

    Drawn by quadwright.geo.raster, since matplotlib's own 3D drawing gets
    wrong which surface is in front. Faces are shaded by a fixed light from
    the northwest, as on a map.

    Proportions are true to the model (no extra vertical stretch beyond
    the config's own vertical_exaggeration), so this shows what the
    finished kit will actually look like.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    meshes, building_centers = [], []
    for node_name in scene.graph.nodes_geometry:
        transform, geometry_name = scene.graph[node_name]
        mesh = scene.geometry[geometry_name].copy()
        mesh.apply_transform(transform)
        rgb = np.asarray(mesh.visual.material.baseColorFactor[:3], dtype=float) / 255
        meshes.append((mesh, rgb))
        if node_name != "base":
            building_centers.append(mesh.bounds.mean(axis=0)[:2])

    fig, (whole, close_up) = plt.subplots(1, 2, figsize=(18, 8), dpi=150)
    _draw_panel(whole, meshes, "whole kit")
    close_up.set_axis_off()
    if building_centers:
        # Crop to the campus core: the middle 80% of building centers in
        # each direction. Using every building's extent instead lets a few
        # outlying ones (a field house, a far parking deck) stretch the
        # "close-up" back to nearly the whole kit.
        centers_xy = np.array(building_centers)
        low = np.percentile(centers_xy, 10, axis=0)
        high = np.percentile(centers_xy, 90, axis=0)
        margin = max(0.1 * max(high - low), 10.0)
        core = [
            (cut, rgb)
            for mesh, rgb in meshes
            if (cut := _cut_block(mesh, low - margin, high + margin)) is not None
        ]
        if core:
            _draw_panel(close_up, core, "campus core close-up")

    if title:
        fig.suptitle(title)
    fig.text(0.13, 0.08, OSM_CREDIT, fontsize=8)
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)


def _cut_block(mesh: trimesh.Trimesh, low_xy: np.ndarray, high_xy: np.ndarray):
    """The piece of a solid inside an upright rectangular block, or None if there is none.

    Really cuts the solid, as a saw would, so the cut faces are closed.
    """
    (min_x, min_y, min_z), (max_x, max_y, max_z) = mesh.bounds
    if min_x >= low_xy[0] and min_y >= low_xy[1] and max_x <= high_xy[0] and max_y <= high_xy[1]:
        return mesh  # wholly inside: nothing to cut
    if min_x >= high_xy[0] or min_y >= high_xy[1] or max_x <= low_xy[0] or max_y <= low_xy[1]:
        return None
    block = trimesh.creation.box(bounds=[[*low_xy, min_z - 1.0], [*high_xy, max_z + 1.0]])
    piece = mesh.intersection(block)
    return None if piece.is_empty else piece


def _draw_panel(ax, meshes: list[tuple[trimesh.Trimesh, np.ndarray]], label: str) -> None:
    triangles = np.concatenate([mesh.triangles for mesh, _ in meshes])
    colors = np.concatenate([_shade(mesh.face_normals, rgb) for mesh, rgb in meshes])
    ax.imshow(rasterize(triangles, colors, view_axes(35, -60), *_PANEL_PX))
    ax.set_axis_off()
    corners = triangles.reshape(-1, 3)
    width, depth, _ = corners.max(axis=0) - corners.min(axis=0)
    ax.set_title(f"{label} ({width:.0f} x {depth:.0f} mm)")


def _shade(normals: np.ndarray, rgb: np.ndarray) -> np.ndarray:
    """Lambert shading: each face's color scaled by how squarely it faces the light."""
    light = np.array([-1.0, 1.0, 1.5])  # from the northwest and above
    light /= np.linalg.norm(light)
    brightness = 0.45 + 0.55 * np.clip(normals @ light, 0.0, 1.0)  # 0.45 ambient floor
    return np.clip(brightness[:, None] * rgb[None, :], 0.0, 1.0)
