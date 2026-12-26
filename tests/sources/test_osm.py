"""FR-02: fetch and cache OSM building footprints, without hitting the network."""

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Polygon

from quadwright.config import CampusArea
from quadwright.sources import osm

AREA = CampusArea(name="example-university", bbox=(-80.000, 35.000, -79.990, 35.008))


def _fake_gdf() -> gpd.GeoDataFrame:
    corners = [(-79.998, 35.004), (-79.997, 35.004), (-79.997, 35.005), (-79.998, 35.005)]
    square = Polygon(corners)
    # osmnx 2.x names these index levels "element"/"id" (was "element_type"/"osmid" in 1.x)
    index = pd.MultiIndex.from_tuples([("way", 100)], names=["element", "id"])
    data = {"building": ["yes"], "geometry": [square]}
    return gpd.GeoDataFrame(data, index=index, crs="EPSG:4326")


def _patch_features_from_bbox(monkeypatch) -> list[int]:
    calls: list[int] = []

    def fake(*_args, **_kwargs):
        calls.append(1)
        return _fake_gdf()

    monkeypatch.setattr(osm.ox, "features_from_bbox", fake)
    return calls


def test_fr02_fetches_and_caches(tmp_path, monkeypatch):
    calls = _patch_features_from_bbox(monkeypatch)

    path = osm.fetch_buildings(AREA, cache_dir=tmp_path)

    assert path == tmp_path / "example-university" / "buildings.geojson"
    assert path.exists()
    assert len(calls) == 1


def test_fr02_second_fetch_is_a_cache_hit(tmp_path, monkeypatch):
    calls = _patch_features_from_bbox(monkeypatch)

    osm.fetch_buildings(AREA, cache_dir=tmp_path)
    osm.fetch_buildings(AREA, cache_dir=tmp_path)

    assert len(calls) == 1  # second call must not hit the (mocked) network again


def test_fr02_raises_if_network_called_unexpectedly(tmp_path, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("should not be called when cache already exists")

    cached = tmp_path / "example-university" / "buildings.geojson"
    cached.parent.mkdir(parents=True)
    cached.write_text('{"type": "FeatureCollection", "features": []}')
    monkeypatch.setattr(osm.ox, "features_from_bbox", boom)

    path = osm.fetch_buildings(AREA, cache_dir=tmp_path)

    assert path == cached


AREA_WITH_BOUNDARY = CampusArea(
    name="unc-charlotte", bbox=(-80.747, 35.297, -80.721, 35.316), boundary_query="UNC Charlotte"
)


def _fake_boundary_gdf() -> gpd.GeoDataFrame:
    corners = [(-80.747, 35.297), (-80.721, 35.297), (-80.721, 35.316), (-80.747, 35.316)]
    return gpd.GeoDataFrame(
        {"display_name": ["UNC Charlotte"]}, geometry=[Polygon(corners)], crs="EPSG:4326"
    )


def test_fr09_fetch_campus_boundary_skips_the_network_without_boundary_query(tmp_path, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("should not be called when boundary_query isn't set")

    monkeypatch.setattr(osm.ox, "geocode_to_gdf", boom)

    assert osm.fetch_campus_boundary(AREA, cache_dir=tmp_path) is None


def test_fr09_fetch_campus_boundary_fetches_and_caches(tmp_path, monkeypatch):
    calls: list[int] = []

    def fake(*_args, **_kwargs):
        calls.append(1)
        return _fake_boundary_gdf()

    monkeypatch.setattr(osm.ox, "geocode_to_gdf", fake)

    path = osm.fetch_campus_boundary(AREA_WITH_BOUNDARY, cache_dir=tmp_path)

    assert path == tmp_path / "unc-charlotte" / "boundary.geojson"
    assert path.exists()
    assert len(calls) == 1


def test_fr09_second_boundary_fetch_is_a_cache_hit(tmp_path, monkeypatch):
    calls: list[int] = []

    def fake(*_args, **_kwargs):
        calls.append(1)
        return _fake_boundary_gdf()

    monkeypatch.setattr(osm.ox, "geocode_to_gdf", fake)

    osm.fetch_campus_boundary(AREA_WITH_BOUNDARY, cache_dir=tmp_path)
    osm.fetch_campus_boundary(AREA_WITH_BOUNDARY, cache_dir=tmp_path)

    assert len(calls) == 1  # second call must not hit the (mocked) network again


def test_fr02_a_new_bbox_is_downloaded_again(tmp_path, monkeypatch):
    # B7: the cache used to be reused whatever area it was for.
    calls = _patch_features_from_bbox(monkeypatch)
    osm.fetch_buildings(AREA, cache_dir=tmp_path)
    moved = AREA.model_copy(update={"bbox": (-79.0, 35.0, -78.99, 35.008)})

    with pytest.raises(osm.StaleCacheError, match="different campus.bbox"):
        osm.cached_buildings(moved, cache_dir=tmp_path)
    osm.fetch_buildings(moved, cache_dir=tmp_path)

    assert len(calls) == 2
    assert osm.cached_buildings(moved, cache_dir=tmp_path) is not None


def test_fr02_caches_from_before_requests_were_saved_still_work(tmp_path):
    assert osm.cached_buildings(AREA, cache_dir=tmp_path) is None
    old = tmp_path / "example-university" / "buildings.geojson"
    old.parent.mkdir(parents=True)
    old.write_text("{}")
    assert osm.cached_buildings(AREA, cache_dir=tmp_path) == old


def test_fr09_cached_boundary_must_exist_and_match_when_configured(tmp_path, monkeypatch):
    assert osm.cached_boundary(AREA, cache_dir=tmp_path) is None  # not asked for
    with pytest.raises(osm.StaleCacheError, match="missing"):
        osm.cached_boundary(AREA_WITH_BOUNDARY, cache_dir=tmp_path)

    monkeypatch.setattr(osm.ox, "geocode_to_gdf", lambda *_a, **_k: _fake_boundary_gdf())
    path = osm.fetch_campus_boundary(AREA_WITH_BOUNDARY, cache_dir=tmp_path)
    assert osm.cached_boundary(AREA_WITH_BOUNDARY, cache_dir=tmp_path) == path
    renamed = AREA_WITH_BOUNDARY.model_copy(update={"boundary_query": "Elsewhere"})
    with pytest.raises(osm.StaleCacheError, match="different"):
        osm.cached_boundary(renamed, cache_dir=tmp_path)
