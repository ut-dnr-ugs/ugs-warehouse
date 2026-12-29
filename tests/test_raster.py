"""Raster identity + STAC mapping (warehouse consumer, docs/RASTER.md + ugs-ingest #169)."""
import pytest

from ugs_warehouse.raster import consume, sink_stac, source
from ugs_warehouse.raster.identity import Raster


def _raster(**kw):
    base = dict(layer="slope", item_id="slope_OFR123_20260601",
                collection="ugs-rasters/slope", datetime_iso="2026-06-01T00:00:00Z")
    return Raster(**{**base, **kw})


def _record(**kw):
    base = {
        "layer": "slope", "item_id": "slope_OFR123_20260601",
        "collection": "ugs-rasters/slope", "datetime": "2026-06-01T00:00:00Z",
        "bbox": [-114, 37, -109, 42], "geometry": None,
        "epsg": 3857, "has_thumbnail": True,
        "title": "Slope of the Wasatch", "description": "Percent-slope raster",
        "data_type": "float32", "units": "percent",
        "ugs_author": "J. Geologist", "ugs_pub_type": "OFR",
        "pub_id": "OFR-123", "is_mosaic": False,
        "staged_cog_uri": "gs://stagedrasters/slope/slope_OFR123_20260601.cog.tif",
    }
    return {**base, **kw}


def test_identity_paths():
    r = _raster()
    assert r.collection == "ugs-rasters/slope"
    assert r.collection_id == "slope"
    assert r.item_id == "slope_OFR123_20260601"
    assert r.cog_object_path == "cog/slope/slope_OFR123_20260601.cog.tif"
    assert r.thumb_object_path == "cog/slope/slope_OFR123_20260601.thumb.png"


def test_build_item_cog_asset_no_webmap_link():
    item = sink_stac.build_item(_raster(), bbox=[-114, 37, -109, 42], geometry=None, has_thumbnail=True)
    assert item["collection"] == "slope"
    # The COG is advertised by its cloud-optimized ASSET (not a web-map-links `cog` link, which
    # isn't a valid web-map-links rel — see raster.sink_stac). STAC Browser/viewer render the asset.
    assert "cloud-optimized" in item["assets"]["cog"]["type"]
    # The canonical COG is in the source CRS, so it is data and NOT visual — a client that drew it
    # over a web-mercator basemap threw rather than rendering (#84).
    assert item["assets"]["cog"]["roles"] == ["data"]
    assert "visual" not in item["assets"]
    assert item["assets"]["thumbnail"]["roles"] == ["thumbnail"]
    assert item["geometry"]["type"] == "Polygon"  # derived from bbox
    assert not any(link["rel"] == "cog" for link in item["links"])
    assert "web-map-links" not in " ".join(item.get("stac_extensions") or [])


def test_stac_item_from_record_binds_columns():
    item = consume.stac_item_from_record(_record(data_type=None))  # null data_type dropped
    assert item["id"] == "slope_OFR123_20260601"
    assert item["collection"] == "slope"
    assert item["properties"]["datetime"] == "2026-06-01T00:00:00Z"
    assert item["properties"]["title"] == "Slope of the Wasatch"
    assert item["properties"]["units"] == "percent"
    # snake_case columns map into the ugs: namespace.
    assert item["properties"]["ugs:author"] == "J. Geologist"
    assert item["properties"]["ugs:pub_type"] == "OFR"
    assert item["properties"]["ugs:pub_id"] == "OFR-123"
    assert item["properties"]["ugs:is_mosaic"] is False  # kept even when False
    assert "data_type" not in item["properties"]


def test_stac_item_from_record_drops_null_units():
    item = consume.stac_item_from_record(_record(units=None))
    assert "units" not in item["properties"]


def test_promote_copies_cog_and_thumb_then_writes(monkeypatch):
    copies: list[tuple[str, str]] = []
    monkeypatch.setattr(consume.gcs, "copy_from_uri",
                        lambda src, dest, **kw: copies.append((src, dest)))
    written = {}
    monkeypatch.setattr(consume.sink_stac, "write",
                        lambda r, **kw: written.setdefault("path", r.cog_object_path))
    consume.promote(_record())
    # COG promoted staged -> public cog path; thumbnail sibling derived from the staged COG uri.
    assert ("gs://stagedrasters/slope/slope_OFR123_20260601.cog.tif",
            "cog/slope/slope_OFR123_20260601.cog.tif") in copies
    assert ("gs://stagedrasters/slope/slope_OFR123_20260601.thumb.png",
            "cog/slope/slope_OFR123_20260601.thumb.png") in copies
    assert written["path"] == "cog/slope/slope_OFR123_20260601.cog.tif"


def test_promote_skips_thumb_when_absent(monkeypatch):
    copies: list[str] = []
    monkeypatch.setattr(consume.gcs, "copy_from_uri",
                        lambda src, dest, **kw: copies.append(dest))
    monkeypatch.setattr(consume.sink_stac, "write", lambda r, **kw: "ok")
    consume.promote(_record(has_thumbnail=False))
    assert copies == ["cog/slope/slope_OFR123_20260601.cog.tif",
                      "cog/slope/slope_OFR123_20260601_3857.cog.tif"]  # no thumb copy


# ---- fetch/alias layer: raw.raster_catalog row -> contract record (pure; DB fetch runs on deploy) ----

def _raw_row(**kw):
    """A raw SELECT row as source.fetch_record sees it — columns already aliased/cast by the SQL
    (publication_date->datetime, bbox_4326::text->bbox_json, ST_AsGeoJSON->geometry_json)."""
    base = {
        "layer": "slope", "item_id": "slope_ofr123_20260601", "collection": "ugs-rasters/slope",
        "datetime": "2026-06-01T00:00:00Z", "bbox_json": "[-114, 37, -109, 42]",
        "geometry_json": '{"type":"Polygon","coordinates":[[[-114,37],[-109,37],[-109,42],[-114,37]]]}',
        "native_crs": "EPSG:26912", "staged_cog_uri": "gs://stagedrasters/slope/slope_ofr123_20260601.cog.tif",
        "title": "Slope", "description": "d", "data_type": "float32", "units": "percent",
        "ugs_author": "J. Geologist", "ugs_pub_type": "OFR", "pub_id": "OFR-123",
        "is_mosaic": False, "has_thumbnail": True,
    }
    return {**base, **kw}


def test_record_from_row_transforms_types():
    rec = source._record_from_row(_raw_row())
    assert rec["bbox"] == [-114, 37, -109, 42]          # jsonb text -> list
    assert rec["geometry"]["type"] == "Polygon"          # ST_AsGeoJSON text -> dict
    assert rec["epsg"] == 26912                          # "EPSG:26912" text -> int
    assert rec["datetime"] == "2026-06-01T00:00:00Z"
    assert rec["pub_id"] == "OFR-123" and rec["is_mosaic"] is False
    # The record feeds consume unchanged — the STAC item binds every mapped property.
    item = consume.stac_item_from_record(rec)
    assert item["properties"]["proj:code"] == "EPSG:26912"
    assert item["properties"]["ugs:pub_id"] == "OFR-123"


def test_record_from_row_null_footprint_and_crs():
    rec = source._record_from_row(_raw_row(geometry_json=None, native_crs=None))
    assert rec["geometry"] is None                       # null footprint -> null geometry (bbox fallback)
    assert rec["epsg"] is None                           # unparseable/absent CRS -> no projection ext


def test_epsg_from_crs_parsing():
    assert source._epsg_from_crs("EPSG:26912") == 26912
    assert source._epsg_from_crs("26912") == 26912
    assert source._epsg_from_crs(None) is None
    assert source._epsg_from_crs("") is None


def test_fetch_record_rejects_malformed_item_id():
    # Guards the (non-parameterizable) postgres_query SQL against injection.
    for bad in ("", "a'; DROP TABLE x;--", "UPPER", "has space", "semi;colon"):
        with pytest.raises(ValueError):
            source.fetch_record(bad)


def test_build_item_carries_the_size_the_copy_reported(monkeypatch):
    """A promote copies server-side, so core.gcs reports a size and no checksum. Publishing the
    size still lets a consumer budget the fetch; a fabricated digest would be worse than none."""
    from ugs_warehouse.core import gcs as core_gcs

    item = sink_stac.build_item(
        _raster(), bbox=[-114, 37, -109, 42], geometry=None, has_thumbnail=True,
        file_meta={"cog": core_gcs.FileMeta(1048576), "thumbnail": core_gcs.FileMeta(2048)})

    assert item["assets"]["cog"]["file:size"] == 1048576
    assert "file:checksum" not in item["assets"]["cog"]
    assert item["assets"]["thumbnail"]["file:size"] == 2048
    # Declared off what the assets carry, not by the caller.
    from ugs_warehouse.core import stac as core_stac
    assert core_stac.FILE_EXT in item["stac_extensions"]


def test_build_item_without_copies_declares_no_file_extension():
    """`stac_item_from_record` builds an item with no promote behind it — it must not claim
    file fields it does not have."""
    item = sink_stac.build_item(_raster(), bbox=[-114, 37, -109, 42], geometry=None,
                                has_thumbnail=True)

    from ugs_warehouse.core import stac as core_stac
    assert "file:size" not in item["assets"]["cog"]
    assert core_stac.FILE_EXT not in item.get("stac_extensions", [])


def test_promote_hands_the_write_what_each_copy_reported(monkeypatch):
    from ugs_warehouse.core import gcs as core_gcs

    sizes = {"cog/slope/slope_OFR123_20260601.cog.tif": 1048576,
             "cog/slope/slope_OFR123_20260601.thumb.png": 2048}
    monkeypatch.setattr(consume.gcs, "copy_from_uri",
                        lambda src, dest, **kw: core_gcs.FileMeta(sizes[dest]))
    seen = {}
    monkeypatch.setattr(consume.sink_stac, "write",
                        lambda r, **kw: seen.update(kw) or "ok")

    consume.promote(_record())

    assert seen["file_meta"] == {"cog": core_gcs.FileMeta(1048576),
                                 "thumbnail": core_gcs.FileMeta(2048)}


def test_promote_reports_the_cog_alone_when_the_thumb_copy_fails(monkeypatch):
    """The thumbnail copy is best-effort — a staged thumb that is not there must not cost the COG
    its size, nor stamp a size for a thumbnail nobody copied."""
    from ugs_warehouse.core import gcs as core_gcs

    def copy(src, dest, **kw):
        if not dest.endswith(".cog.tif") or dest.endswith("_3857.cog.tif"):
            raise FileNotFoundError(dest)
        return core_gcs.FileMeta(4096)

    monkeypatch.setattr(consume.gcs, "copy_from_uri", copy)
    seen = {}
    monkeypatch.setattr(consume.sink_stac, "write", lambda r, **kw: seen.update(kw) or "ok")

    consume.promote(_record())

    assert seen["file_meta"] == {"cog": core_gcs.FileMeta(4096)}


def test_the_visual_asset_is_the_web_mercator_copy(monkeypatch):
    """#84: the viewer takes `visual` at its word. Pointing it at the native-CRS COG made it throw
    'projection EPSG:26912 is not supported', so the role belongs to the reprojected derivative."""
    from ugs_warehouse.core import gcs as core_gcs

    monkeypatch.setattr(consume.gcs, "copy_from_uri",
                        lambda src, dest, **kw: core_gcs.FileMeta(1024))
    seen = {}
    monkeypatch.setattr(consume.sink_stac, "write", lambda r, **kw: seen.update(kw) or "ok")
    consume.promote(_record(epsg=26912))

    item = sink_stac.build_item(_raster(), bbox=[-114, 37, -109, 42], geometry=None,
                                proj_epsg=26912, has_webmercator=True,
                                file_meta=seen["file_meta"])

    assert item["assets"]["cog"]["roles"] == ["data"]
    assert item["assets"]["visual"]["roles"] == ["visual"]
    assert item["assets"]["visual"]["proj:code"] == "EPSG:3857"
    assert item["assets"]["visual"]["href"].endswith("_3857.cog.tif")
    # The item-level CRS still describes the canonical raster; the asset overrides it.
    assert item["properties"]["proj:code"] == "EPSG:26912"


def test_no_staged_derivative_means_no_visual_claim(monkeypatch):
    """Nothing renderable is published, so nothing renderable is advertised. A `visual` a client
    cannot draw is worse than an absent one — that is what produced the live error."""
    from ugs_warehouse.core import gcs as core_gcs

    def copy(src, dest, **kw):
        if dest.endswith("_3857.cog.tif"):
            raise FileNotFoundError(dest)
        return core_gcs.FileMeta(2048)

    monkeypatch.setattr(consume.gcs, "copy_from_uri", copy)
    seen = {}
    monkeypatch.setattr(consume.sink_stac, "write", lambda r, **kw: seen.update(kw) or "ok")
    consume.promote(_record())

    assert "visual" not in seen["file_meta"]
    assert seen["has_webmercator"] is False


def test_a_data_type_outside_the_stac_enum_is_moved_aside():
    """`data_type` is a closed enum of pixel types. The producer sends what the raster means, not
    how it is stored, and "categorical" made both raster items fail pystac and rashid (#255).
    Properties arrive from the promote message and are published unread, so the check belongs here."""
    props = consume._properties(_record(data_type="categorical"))

    assert props["data_type"] == "other"        # the escape hatch the enum provides
    assert props["ugs:data_type"] == "categorical"   # the producer's word, kept where it is legal


def test_a_real_pixel_type_is_left_alone():
    props = consume._properties(_record(data_type="float32"))

    assert props["data_type"] == "float32"
    assert "ugs:data_type" not in props


def test_review_catalog_defaults_cog_prefix_to_review(monkeypatch):
    from ugs_warehouse.core import config as core_config

    monkeypatch.delenv("WAREHOUSE_RASTER_COG_PREFIX", raising=False)
    monkeypatch.setattr(core_config, "IS_REVIEW_CATALOG", True)
    r = _raster(layer="hazards_insar_mask_all", item_id="hazards_insar_mask_all_20261228",
                collection="ugs-rasters/hazards_insar_mask_all")
    assert r.cog_object_path == "review/cog/hazards_insar_mask_all/hazards_insar_mask_all_20261228.cog.tif"
    assert r.webmercator_cog_object_path == "review/cog/hazards_insar_mask_all/hazards_insar_mask_all_20261228_3857.cog.tif"
    assert r.thumb_object_path == "review/cog/hazards_insar_mask_all/hazards_insar_mask_all_20261228.thumb.png"


def test_consume_respects_no_refresh(monkeypatch):
    monkeypatch.setattr(consume.source, "fetch_record", lambda iid: _record(item_id=iid))
    monkeypatch.setattr(consume, "promote", lambda rec: f"review/stac/ugs-rasters/slope/{rec['item_id']}.json")
    refreshed: list[bool] = []
    monkeypatch.setattr(consume.stac, "refresh_catalog", lambda **kw: refreshed.append(True))

    path = consume.consume("slope_ofr123_20260601", refresh=False)
    assert path is not None and path.endswith("slope_ofr123_20260601.json")
    assert refreshed == []
