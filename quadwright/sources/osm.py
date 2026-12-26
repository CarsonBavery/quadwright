"""Fetch and cache OSM building footprints and campus boundaries (FR-02, FR-09).

Beside each cached file is a small `<name>.request.json` saying what was
asked for. Without it, changing `bbox` or `boundary_query` in the config
would go on using data for the old area, with nothing to show for it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import osmnx as ox

from quadwright.config import CampusArea


class StaleCacheError(RuntimeError):
    """Raised when cached OSM data was downloaded for a different config."""


def cached_buildings(area: CampusArea, cache_dir: str | Path = "data/raw") -> Path | None:
    """The campus's cached buildings, or None if they haven't been fetched.

    Raises StaleCacheError if they are for another bbox.
    """
    path = Path(cache_dir) / area.name / "buildings.geojson"
    if not path.exists():
        return None
    if not _matches_request(path, _buildings_request(area)):
        raise StaleCacheError(f"{path} was downloaded for a different campus.bbox")
    return path


def cached_boundary(area: CampusArea, cache_dir: str | Path = "data/raw") -> Path | None:
    """The campus's cached boundary, or None if the config doesn't ask for one.

    Raises StaleCacheError if it does and there is none, or it is another
    place's: without it, off-campus buildings would quietly join the kit.
    """
    if area.boundary_query is None:
        return None
    path = Path(cache_dir) / area.name / "boundary.geojson"
    if not path.exists():
        raise StaleCacheError(f"campus.boundary_query is set, but {path} is missing")
    if not _matches_request(path, _boundary_request(area)):
        raise StaleCacheError(f"{path} was downloaded for a different campus.boundary_query")
    return path


def _buildings_request(area: CampusArea) -> dict[str, Any]:
    return {"bbox": list(area.bbox)}


def _boundary_request(area: CampusArea) -> dict[str, Any]:
    return {"boundary_query": area.boundary_query}


def _request_path(cache_path: Path) -> Path:
    return cache_path.with_suffix(".request.json")


def _matches_request(cache_path: Path, request: dict[str, Any]) -> bool:
    """Whether a cached file answers this request. Files from before requests were saved do."""
    saved = _request_path(cache_path)
    return not saved.exists() or json.loads(saved.read_text(encoding="utf-8")) == request


def _save(gdf: Any, cache_path: Path, request: dict[str, Any]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_file(cache_path, driver="GeoJSON")
    _request_path(cache_path).write_text(json.dumps(request, indent=2), encoding="utf-8")


def fetch_buildings(area: CampusArea, cache_dir: str | Path = "data/raw") -> Path:
    """Download building footprints for the campus bbox, caching to GeoJSON.

    Returns the cache path without hitting the network if it already holds
    this bbox, so re-running `fetch` is free and idempotent.
    """
    cache_path = Path(cache_dir) / area.name / "buildings.geojson"
    if cache_path.exists() and _matches_request(cache_path, _buildings_request(area)):
        return cache_path

    gdf = ox.features_from_bbox(area.bbox, tags={"building": True})
    gdf = gdf.reset_index()  # keep element/id as columns, not just the index
    _save(gdf, cache_path, _buildings_request(area))
    return cache_path


def fetch_campus_boundary(area: CampusArea, cache_dir: str | Path = "data/raw") -> Path | None:
    """Download and cache the campus's real OSM boundary polygon, if configured.

    `area.bbox` is always a rectangle, so it inevitably includes whatever's
    nearby -- off-campus housing, gas stations, restaurants. The boundary
    polygon is what `load_buildings` filters against (FR-09) to keep only
    buildings actually on campus. Returns None without touching the network
    when `area.boundary_query` isn't set (e.g. a synthetic campus with no
    real-world OSM entity to look up).
    """
    if area.boundary_query is None:
        return None

    cache_path = Path(cache_dir) / area.name / "boundary.geojson"
    if cache_path.exists() and _matches_request(cache_path, _boundary_request(area)):
        return cache_path

    gdf = ox.geocode_to_gdf(area.boundary_query)
    _save(gdf, cache_path, _boundary_request(area))
    return cache_path
