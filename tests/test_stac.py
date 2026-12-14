"""Shared STAC builders — the collections-layout catalog (derive-from-truth refresh)."""
import json
from unittest.mock import patch

import pytest

from ugs_warehouse.core import config, stac
from ugs_warehouse.pubs import identity
from ugs_warehouse.pubs import sink_stac as pubs_sink
from ugs_warehouse.pubs.sink_stac import collection_group


def _publication(p, **kw):
    """A publication's (collection, items), offline."""
    with patch("ugs_warehouse.core.stac.prior_collection_field", return_value=None):
        return pubs_sink.build_publication(p, [], **{"registered_dois": frozenset(), **kw})


def test_pub_collections_author_a_topic_category():
    """A UGS publication is our own product, so asserting its category is not a guess."""
    coll, _ = _publication({"series_id": "DS-8", "pub_name": "Test Pub", "series": "DS"})
    assert coll["ugs:topic_category"] == "geoscientificInformation"


def test_collection_group_routes_md_external_and_ugs():
    # Mining District Files → their own collection regardless of publisher.
    assert collection_group({"series_id": "MD-100", "pub_publisher": "USGS"}) == identity.MINING_DISTRICT_COLLECTION
    # UGS / UGMS / blank publisher → the main UGS catalog.
    assert collection_group({"series_id": "OFR-1", "pub_publisher": "UGS"}) == identity.PUBLICATIONS_COLLECTION
    assert collection_group({"series_id": "B-1", "pub_publisher": "UGMS"}) == identity.PUBLICATIONS_COLLECTION
    assert collection_group({"series_id": "M-1", "pub_publisher": ""}) == identity.PUBLICATIONS_COLLECTION
    # USGS-authored Utah geologic quads stay in the main catalog (the COG-worthy maps).
    assert collection_group({"series_id": "GQ-968", "pub_publisher": "USGS"}) == identity.PUBLICATIONS_COLLECTION
    # Foreign publishers UGS only hosts → external.
    assert collection_group({"series_id": "X-1", "pub_publisher": "BYU"}) == identity.EXTERNAL_COLLECTION


def test_bbox_polygon_is_closed_ring():
    poly = stac.bbox_polygon([0, 1, 2, 3])
    assert poly["type"] == "Polygon"
    ring = poly["coordinates"][0]
    assert ring[0] == [0, 1] and ring[2] == [2, 3]
    assert ring[0] == ring[-1]  # closed


def test_prettify_titlecases_snake_id():
    assert stac.prettify("geothermal_kgra") == "Geothermal Kgra"
    assert stac.prettify("enmin_ccus_cbcounty") == "Enmin Ccus Cbcounty"


def test_pmtiles_link():
    link = stac.pmtiles_link("http://x/a.pmtiles", ["lyr"])
    assert link["rel"] == "pmtiles"
    assert link["type"] == "application/vnd.pmtiles"
    assert link["pmtiles:layers"] == ["lyr"]


def test_build_item_has_nested_links_and_datetime():
    item = stac.build_item(
        item_id="x", collection="ugs-serving-topics", geometry=None, bbox=[0, 1, 2, 3],
        datetime_iso="2026-01-01T00:00:00Z", properties={"a": 1}, assets={},
        extra_links=[{"rel": "pmtiles", "href": "h"}], stac_extensions=[stac.WEB_MAP_LINKS_EXT],
    )
    assert item["id"] == "x" and item["collection"] == "ugs-serving-topics"
    rels = {link["rel"] for link in item["links"]}
    assert {"root", "parent", "collection", "self", "pmtiles"} <= rels
    assert item["properties"]["datetime"] == "2026-01-01T00:00:00Z"
    assert item["properties"]["a"] == 1
    assert item["stac_extensions"] == [stac.WEB_MAP_LINKS_EXT]


def test_build_item_proj_extension():
    item = stac.build_item(
        item_id="x", collection="c", geometry=None, bbox=[0, 1, 2, 3],
        datetime_iso=None, properties={}, assets={}, proj_epsg=4326,
    )
    assert item["properties"]["proj:code"] == "EPSG:4326"
    assert "proj:epsg" not in item["properties"]   # full swap to v2.0.0
    assert stac.PROJ_EXT in item["stac_extensions"]


def test_build_item_declares_versioning_extension_when_versioned():
    item = stac.build_item(
        item_id="M-299DM", collection="M", collection_path="ugs-publications/M",
        geometry=None, bbox=None, datetime_iso="1998-01-01T00:00:00Z",
        properties={"version": "1998", "deprecated": False}, assets={},
    )
    assert stac.VERSION_EXT in item["stac_extensions"]
    assert item["properties"]["version"] == "1998"
    assert item["properties"]["deprecated"] is False


def test_build_item_omits_versioning_extension_when_unversioned():
    item = stac.build_item(
        item_id="M-299DM", collection="M", collection_path="ugs-publications/M",
        geometry=None, bbox=None, datetime_iso=None, properties={}, assets={},
    )
    assert stac.VERSION_EXT not in (item.get("stac_extensions") or [])


def test_extent_unions_bboxes_and_datetimes():
    items = [
        {"bbox": [-114, 37, -111, 40], "properties": {"datetime": "2026-01-01T00:00:00Z"}},
        {"bbox": [-112, 38, -109, 42], "properties": {"datetime": "2026-06-01T00:00:00Z"}},
    ]
    ext = stac._extent(items)
    assert ext["spatial"]["bbox"] == [[-114, 37, -109, 42]]
    assert ext["temporal"]["interval"] == [["2026-01-01T00:00:00Z", "2026-06-01T00:00:00Z"]]


def test_extent_falls_back_to_utah_when_no_bbox():
    ext = stac._extent([{"properties": {}}])
    assert ext["spatial"]["bbox"] == [stac.UTAH_BBOX]
    assert ext["temporal"]["interval"] == [[None, None]]


def test_root_doc_sorts_child_hrefs(monkeypatch):
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])  # isolate local children
    doc = stac._root_doc([{"href": "./b/collection.json", "title": "B", "count": 2},
                          {"href": "./a/collection.json", "title": "A", "count": 1}])
    assert doc["type"] == "Catalog"
    kids = [(lnk["href"], lnk.get("title"), lnk.get("ugs:item_count"))
            for lnk in doc["links"] if lnk["rel"] == "child"]
    assert kids == [("./a/collection.json", "A", 1), ("./b/collection.json", "B", 2)]


def test_root_doc_federates_prod_only_in_review(monkeypatch):
    kids = [{"href": "./a/collection.json", "title": "A", "count": 1}]
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])  # isolate the prod-self link

    # Public catalog: no external federation link.
    monkeypatch.setattr(stac.config, "IS_REVIEW_CATALOG", False)
    hrefs = [lnk["href"] for lnk in stac._root_doc(kids)["links"] if lnk["rel"] == "child"]
    assert not any(h.startswith("http") for h in hrefs)

    # Review catalog: adds a rel=child link to the public prod catalog (federated, not duplicated).
    monkeypatch.setattr(stac.config, "IS_REVIEW_CATALOG", True)
    monkeypatch.setattr(stac.config, "PUBLIC_CATALOG_URL", "https://cdn.example/warehouse/stac/catalog.json")
    links = stac._root_doc(kids)["links"]
    prod = [lnk for lnk in links if lnk["rel"] == "child" and lnk["href"].startswith("http")]
    assert len(prod) == 1
    assert prod[0]["href"] == "https://cdn.example/warehouse/stac/catalog.json"


def test_root_doc_federates_external_catalogs(monkeypatch):
    # EXTERNAL_CATALOGS (e.g. USWB) become rel=child links of the root, in BOTH prod
    # and review (unlike the prod-self link, which is review-only).
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS",
                        [("https://ext.example/stac/catalog.json", "Ext")])
    monkeypatch.setattr(stac.config, "IS_REVIEW_CATALOG", False)
    links = stac._root_doc([{"href": "./a/collection.json", "title": "A", "count": 1}])["links"]
    ext = [lnk for lnk in links if lnk["rel"] == "child" and lnk["href"].startswith("http")]
    assert len(ext) == 1
    assert ext[0]["href"] == "https://ext.example/stac/catalog.json"
    assert ext[0]["title"] == "Ext"


def test_collection_doc_sorts_items_and_links_the_service_root():
    doc = stac._collection_doc("ugs-geologic-maps", "ugs-geologic-maps", ["i2", "i1"])
    assert doc["type"] == "Collection"
    items = [link["href"] for link in doc["links"] if link["rel"] == "item"]
    assert items == ["./i1/i1.json", "./i2/i2.json"]
    # The service root, NOT /collections/<collection>: featureserv keys its collections by STAC
    # item id, so a per-collection path 404s on every host (it named nothing that ever existed).
    svc = [lnk["href"] for lnk in doc["links"] if lnk["rel"] == "service"]
    assert svc == [f"{stac.PGF_BASE_URL}/collections"]
    assert any(lnk["rel"] == "root" and lnk["href"] == "../catalog.json" for lnk in doc["links"])


def test_nested_serving_topic_collection_keeps_a_service_link():
    """The schema collections ARE what featureserv serves — depth alone must not hide the link."""
    doc = stac._collection_doc("hazards", "ugs-serving-topics/hazards", ["hazards_qfaults"])
    assert [lnk["href"] for lnk in doc["links"] if lnk["rel"] == "service"] \
        == [f"{stac.PGF_BASE_URL}/collections"]


def test_collection_doc_nested_series_depth_and_no_service():
    doc = stac._collection_doc("DS", "ugs-publications/DS", ["DS-2", "DS-1"], title="Data Series")
    assert doc["id"] == "DS" and doc["title"] == "Data Series"
    assert any(lnk["rel"] == "root" and lnk["href"] == "../../catalog.json" for lnk in doc["links"])
    assert any(lnk["rel"] == "parent" and lnk["href"] == "../catalog.json" for lnk in doc["links"])
    assert not any(lnk["rel"] == "service" for lnk in doc["links"])


def test_subcatalog_doc_children():
    doc = stac._subcatalog_doc("ugs-publications",
                               [{"id": "OFR", "title": "Open File Report", "count": 3},
                                {"id": "DS", "title": "Data Series", "count": 2}],
                               title="Publications")
    assert doc["type"] == "Catalog"
    assert doc["ugs:item_count"] == 5  # top-level prefixed extra, not `summaries` (Catalogs lack it)
    kids = [(lnk["href"], lnk.get("title"), lnk.get("ugs:item_count"))
            for lnk in doc["links"] if lnk["rel"] == "child"]
    assert kids == [("./DS/collection.json", "Data Series", 2),
                    ("./OFR/collection.json", "Open File Report", 3)]


def test_group_items_nested_series_paths():
    p = config.STAC_PREFIX
    paths = [
        f"{p}/ugs-publications/DS/DS-8/DS-8.json",
        f"{p}/ugs-publications/OFR/OFR-1/OFR-1.json",
        f"{p}/ugs-publications/DS/collection.json",
        f"{p}/ugs-publications/catalog.json",
    ]
    groups = stac._group_items(paths)
    assert groups["ugs-publications/DS"] == ["DS-8"]
    assert groups["ugs-publications/OFR"] == ["OFR-1"]


def test_group_items_keeps_only_nested_item_paths():
    p = config.STAC_PREFIX
    paths = [
        f"{p}/ugs-serving-topics/x/x.json",
        f"{p}/ugs-serving-topics/y/y.json",
        f"{p}/catalog.json",                          # root, skipped
        f"{p}/ugs-serving-topics/collection.json",    # collection doc, skipped
    ]
    groups = stac._group_items(paths)
    assert sorted(groups["ugs-serving-topics"]) == ["x", "y"]


def test_group_items_nested_serving_topic_paths():
    p = config.STAC_PREFIX
    paths = [
        f"{p}/ugs-serving-topics/hazards/hazards_qfaults/hazards_qfaults.json",
        f"{p}/ugs-serving-topics/emp/enmin_ucrc_wells/enmin_ucrc_wells.json",
        f"{p}/ugs-serving-topics/items.json",             # rollup index, skipped
        f"{p}/ugs-serving-topics/hazards/items.json",     # per-collection index, skipped
        f"{p}/ugs-serving-topics/catalog.json",           # sub-catalog doc, skipped
    ]
    groups = stac._group_items(paths)
    assert groups == {"ugs-serving-topics/hazards": ["hazards_qfaults"],
                      "ugs-serving-topics/emp": ["enmin_ucrc_wells"]}


def test_subcatalog_items_index_link_is_opt_in():
    kids = [{"id": "hazards", "title": "Geologic Hazards", "count": 1}]
    assert not any(lnk["rel"] == stac.INDEX_REL
                   for lnk in stac._subcatalog_doc("ugs-publications", kids)["links"])
    rolled = stac._subcatalog_doc("ugs-serving-topics", kids, items_index=True)
    assert any(lnk["rel"] == stac.INDEX_REL and lnk["href"] == "./items.json"
               for lnk in rolled["links"])


def test_index_link_never_uses_the_reserved_items_rel():
    """rel:"items" means an ItemCollection endpoint; ours is a compact custom index, and a
    standard client that follows it there rejects the whole collection."""
    docs = [stac._subcatalog_doc("ugs-serving-topics", [{"id": "hazards", "count": 1}], items_index=True),
            stac._collection_doc("hazards", "ugs-serving-topics/hazards", ["hazards_qfaults"])]
    for doc in docs:
        assert not any(lnk["rel"] == "items" for lnk in doc["links"])


def _related_item() -> dict:
    return {
        "id": "enmin_ucrc_wells",
        "collection": "emp",
        "properties": {"title": "UCRC Wells", "ugs:dbt_schema": "emp"},
        "assets": {"boxes": {
            "href": "https://x/boxes.parquet", "type": "application/vnd.apache.parquet",
            "roles": ["data", "related"], "title": "Boxes",
            "ugs:foreign_keys": [{"fields": ["uwi"], "reference": {"resource": "enmin_ucrc_wells",
                                                                   "fields": ["uwi"]}}],
            "table:columns": [{"name": "uwi"}, {"name": "box_number"}],
        }},
    }


def test_index_entry_self_link_resolves_to_the_item_doc():
    """The index trims assets, so consumers needing join metadata must be able to reach the
    full item. Leaf index sits in the collection dir; the rollup one level above it."""
    leaf = stac._index_entry(_related_item())
    assert {"rel": "self", "href": "./enmin_ucrc_wells/enmin_ucrc_wells.json",
            "type": "application/geo+json"} in leaf["links"]
    rolled = stac._index_entry(_related_item(), rollup=True)
    assert any(lnk["rel"] == "self" and lnk["href"] == "./emp/enmin_ucrc_wells/enmin_ucrc_wells.json"
               for lnk in rolled["links"])


def test_index_entry_assets_stay_summaries():
    """Widening this allowlist is a cost every list view pays. Consumers follow `self` instead —
    reading join metadata off the index is what broke related tables in the viewer
    (UGS-GIO/ugs-map-viewer#491)."""
    asset = stac._index_entry(_related_item())["assets"]["boxes"]
    assert set(asset) == {"href", "type", "roles", "title"}
    assert "ugs:foreign_keys" not in asset and "table:columns" not in asset


def test_index_entry_keeps_the_overview_tolerance():
    overview = {"href": "x_overview_1.parquet", "roles": ["ugs:overview"], "ugs:simplify_tolerance": 0.00068,
                "file:size": 1}
    asset = stac._index_entry({"id": "x", "assets": {"overview_1": overview}})["assets"]["overview_1"]
    assert asset == {"href": "x_overview_1.parquet", "roles": ["ugs:overview"], "ugs:simplify_tolerance": 0.00068}


def test_index_entry_keeps_web_map_links_alongside_self():
    item = {**_related_item(), "links": [
        {"rel": "self", "href": "./enmin_ucrc_wells.json"},          # item-relative, not reusable
        {"rel": "pmtiles", "href": "https://x/w.pmtiles", "type": "application/vnd.pmtiles",
         "pmtiles:layers": ["enmin_ucrc_wells"]},
    ]}
    links = stac._index_entry(item)["links"]
    assert [lnk["rel"] for lnk in links] == ["self", "pmtiles"]
    # The item's own `self` is relative to its own directory — the index must not copy it through.
    assert links[0]["href"] == "./enmin_ucrc_wells/enmin_ucrc_wells.json"


def _gen_local_catalog():
    """The local-catalog generator inlines core/stac's builders (it can't import core/stac —
    that pulls obstore, absent from the local env), so load it by path."""
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "viewer" / "scripts" / "gen_local_catalog.py"
    spec = importlib.util.spec_from_file_location("gen_local_catalog", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_local_catalog_index_entries_match_production():
    """A local catalog that carries more than production is a bug the laptop can't reproduce:
    related tables resolved in dev off metadata prod strips, and 2.8.0 shipped without them
    (UGS-GIO/ugs-map-viewer#491). The two builders must agree entry for entry."""
    item = {**_related_item(), "bbox": [-114.0, 37.0, -109.0, 42.0], "links": [
        {"rel": "pmtiles", "href": "https://x/w.pmtiles", "type": "application/vnd.pmtiles"},
    ]}
    local = _gen_local_catalog()
    for rollup in (False, True):
        assert local._index_entry(item, rollup=rollup) == stac._index_entry(item, rollup=rollup)


def test_local_catalog_collection_service_link_matches_production():
    """gen_local_catalog inlines a simplified `_collection_doc`; the OGC API Features service link
    it writes must still match production's, or the local dev catalog advertises a link that 404s
    (featureserv keys collections by item id, so `/collections/<collection>` never existed) or points
    at a dead host. The whole-doc can differ (simplified), but the service link is the same shape as
    prod: `/collections` root, "OGC API Features service", and present on the SAME nodes
    (flat + serving-topic schemas). Guards the divergence UGS-GIO/ugs-warehouse#289 fixes."""
    local = _gen_local_catalog()

    def service(doc: dict) -> list[dict]:
        return [{k: lk.get(k) for k in ("rel", "href", "type", "title")}
                for lk in doc["links"] if lk["rel"] == "service"]

    for path in ("ugs-geologic-maps", "ugs-serving-topics/hazards", "ugs-publications/DS"):
        cid = path.split("/")[-1]
        assert service(local._collection_doc(path, ["x"])) \
            == service(stac._collection_doc(cid, path, ["x"])), path


def _mem_gcs(monkeypatch):
    store: dict[str, bytes] = {}

    def _upload(local: str, path: str, **k):
        # item_mirror uploads a real file; keep the bytes so a test can read the mirror back.
        with open(local, "rb") as fh:
            body = fh.read()
        store[path] = body
        return stac.gcs.FileMeta(len(body), "1220" + "ee" * 32)

    monkeypatch.setattr(stac.gcs, "upload", _upload)
    monkeypatch.setattr(stac.gcs, "put_bytes", lambda b, p, **k: store.__setitem__(p, b))
    monkeypatch.setattr(stac.gcs, "get_bytes", lambda p: store[p])
    monkeypatch.setattr(stac.gcs, "list_paths", lambda pre: [k for k in store if k.startswith(pre)])
    return store


def test_group_title_only_inherits_pub_type_under_a_pub_catalog():
    """A pub series IS its pub type; anywhere else that field describes the source publication,
    so inheriting it mislabels the group — `geolmap_24k_series` was titled "Open File Report" (#86)."""
    ofr_items = [{"properties": {"ugs:pub_type": "Open File Report"}}]
    assert stac._group_title("ugs-publications", ofr_items) == "Open File Report"
    # Rasters built from OFR plates carry the same property — the group must not take it.
    assert stac._group_title("ugs-rasters", ofr_items) is None
    assert stac._group_title("ugs-serving-topics", ofr_items) is None


def test_group_title_prefers_an_ingest_supplied_collection_title():
    items = [{"properties": {"ugs:pub_type": "Open File Report",
                             stac.COLLECTION_TITLE_PROP: "24k Geologic Map Series"}}]
    assert stac._group_title("ugs-rasters", items) == "24k Geologic Map Series"
    assert stac._group_title("ugs-publications", items) == "24k Geologic Map Series"  # wins over pub type


def test_refresh_catalog_prefers_nested_layout_over_flat_leftovers(monkeypatch, capsys):
    """A flat-layout item left behind under ugs-serving-topics must not flip the root back to a
    flat collection: that hid every per-schema topic in the review catalog (#469)."""
    import json

    from ugs_warehouse.vector import sink_stac as vec_sink

    store = _mem_gcs(monkeypatch)
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])
    nested = stac.build_item(
        item_id="hazards_new_topic", collection="hazards",
        collection_path=vec_sink.collection_path("hazards"),
        geometry=stac.bbox_polygon([0, 1, 2, 3]), bbox=[0, 1, 2, 3],
        datetime_iso="2026-01-01T00:00:00Z", properties={"ugs:dbt_schema": "hazards"}, assets={})
    stac.write_item(nested)
    leftover = stac.build_item(
        item_id="hazards_old_topic", collection=stac.SERVING_TOPICS_CATALOG,
        collection_path=stac.SERVING_TOPICS_CATALOG,
        geometry=stac.bbox_polygon([0, 1, 2, 3]), bbox=[0, 1, 2, 3],
        datetime_iso="2026-01-01T00:00:00Z", properties={}, assets={})
    stac.write_item(leftover)

    stac.refresh_catalog()
    p = config.STAC_PREFIX

    root = json.loads(store[f"{p}/catalog.json"])
    assert [lnk["href"] for lnk in root["links"] if lnk["rel"] == "child"] == [
        "./ugs-serving-topics/catalog.json"]
    assert next(lnk for lnk in root["links"] if lnk["rel"] == "child")["ugs:item_count"] == 1
    sub = json.loads(store[f"{p}/ugs-serving-topics/catalog.json"])
    assert [lnk["href"] for lnk in sub["links"] if lnk["rel"] == "child"] == ["./hazards/collection.json"]
    # The rollup consumers read (featureserv, tiles) holds only the nested topic, and no orphaned
    # flat collection is written for the leftover.
    rollup = json.loads(store[f"{p}/ugs-serving-topics/items.json"])
    assert "hazards_new_topic" in json.dumps(rollup) and "hazards_old_topic" not in json.dumps(rollup)
    assert f"{p}/ugs-serving-topics/collection.json" not in store
    assert "hazards_old_topic" in capsys.readouterr().err


def test_refresh_catalog_nests_serving_topics_by_schema(monkeypatch):
    """Serving topics split into per-schema collections under a `ugs-serving-topics` sub-catalog,
    with a rollup items.json so one-URL consumers (featureserv, tiles, ops) keep working."""
    import json

    from ugs_warehouse.vector import sink_stac as vec_sink

    store = _mem_gcs(monkeypatch)
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])  # isolate local nesting from federation
    for schema, iid in (("hazards", "hazards_qfaults"), ("emp", "enmin_ucrc_wells")):
        item = stac.build_item(
            item_id=iid, collection=schema, collection_path=vec_sink.collection_path(schema),
            geometry=stac.bbox_polygon([0, 1, 2, 3]), bbox=[0, 1, 2, 3],
            datetime_iso="2026-01-01T00:00:00Z",
            properties={"ugs:dbt_schema": schema}, assets={})
        stac.write_item(item)

    stac.refresh_catalog()
    p = config.STAC_PREFIX

    # Root -> sub-catalog (not a flat collection), carrying both schemas' items.
    root = json.loads(store[f"{p}/catalog.json"])
    kids = [lnk["href"] for lnk in root["links"] if lnk["rel"] == "child"]
    assert kids == ["./ugs-serving-topics/catalog.json"]

    sub = json.loads(store[f"{p}/ugs-serving-topics/catalog.json"])
    assert sub["type"] == "Catalog" and sub["ugs:item_count"] == 2
    assert [lnk["href"] for lnk in sub["links"] if lnk["rel"] == "child"] == [
        "./emp/collection.json", "./hazards/collection.json"]

    # Each schema is a real Collection. Its title is the prettified schema name — nothing is
    # authored for a group with no upstream label — and it points at the Features service root.
    hazards = json.loads(store[f"{p}/ugs-serving-topics/hazards/collection.json"])
    assert hazards["type"] == "Collection" and hazards["id"] == "hazards"
    assert hazards["title"] == "Hazards"
    assert [lnk["href"] for lnk in hazards["links"] if lnk["rel"] == "service"] \
        == [f"{stac.PGF_BASE_URL}/collections"]

    # A nested item's relative links must resolve to real objects — the depth math is off-by-one
    # bait, and a wrong `../` only shows up as a broken catalog in a client, never as an error here.
    import posixpath
    item_obj = f"{p}/ugs-serving-topics/hazards/hazards_qfaults/hazards_qfaults.json"
    item = json.loads(store[item_obj])
    for rel in ("root", "parent", "collection"):
        href = next(lnk["href"] for lnk in item["links"] if lnk["rel"] == rel)
        assert posixpath.normpath(posixpath.join(posixpath.dirname(item_obj), href)) in store, rel

    # Rollup index spans every child collection; per-collection indexes stay scoped.
    rollup = json.loads(store[f"{p}/ugs-serving-topics/items.json"])
    assert {it["id"] for it in rollup["items"]} == {"hazards_qfaults", "enmin_ucrc_wells"}
    scoped = json.loads(store[f"{p}/ugs-serving-topics/hazards/items.json"])
    assert [it["id"] for it in scoped["items"]] == ["hazards_qfaults"]

    root_idx = json.loads(store[f"{p}/items.json"])
    assert root_idx["count"] == 2
    for e in root_idx["items"]:
        href = e["links"][0]["href"]
        assert posixpath.normpath(posixpath.join(p, href)) in store, href


def _pub_coll_doc(sid, **over):
    doc = {"type": "Collection", "id": sid, "title": sid, "links": [],
           "extent": {"spatial": {"bbox": [[-112.0, 40.0, -111.0, 41.0]]},
                      "temporal": {"interval": [["2020-01-01T00:00:00Z", None]]}}}
    doc.update(over)
    return doc


def _pub_refresh_store(monkeypatch, docs):
    import json

    store = _mem_gcs(monkeypatch)
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])
    for sid, doc in docs.items():
        store[f"{config.STAC_PREFIX}/ugs-publications/DS/{sid}/collection.json"] = json.dumps(doc).encode()
    return store


def test_index_defect_names_what_a_pub_collection_lacks():
    assert stac._index_defect([]) == "not a JSON object (list)"
    assert stac._index_defect("x") == "not a JSON object (str)"
    assert stac._index_defect(_pub_coll_doc("DS-1", extent={})) == "no extent.spatial.bbox[0]"
    assert stac._index_defect(_pub_coll_doc("DS-1", extent={"spatial": {"bbox": [[]]}})) \
        == "no extent.spatial.bbox[0]"
    assert stac._index_defect(_pub_coll_doc("DS-1")) is None


@pytest.mark.parametrize("sid,bad,defect", [
    ("DS-2", {"id": None}, "no id"),
    ("DS-4", {"extent": {"temporal": {"interval": [["2020-01-01T00:00:00Z", None]]}}},
     "no extent.spatial.bbox[0]"),
    ("DS-3", {"extent": {"spatial": {"bbox": [[-112.0, 40.0, -111.0, 41.0]]},
                         "temporal": {"interval": [[]]}}}, "empty extent.temporal.interval"),
])
def test_refresh_reports_a_malformed_pub_collection_and_carries_on(monkeypatch, sid, bad, defect):
    import json

    store = _pub_refresh_store(monkeypatch, {"DS-1": _pub_coll_doc("DS-1"),
                                             sid: _pub_coll_doc(sid, **bad)})
    problems = stac.refresh_catalog()

    assert len(problems) == 1
    assert f"malformed collection.json: ugs-publications/DS/{sid}: {defect}" in problems[0]
    p = config.STAC_PREFIX
    series = json.loads(store[f"{p}/ugs-publications/DS/items.json"])
    assert [e["id"] for e in series["items"]] == ["DS-1"]
    root = json.loads(store[f"{p}/items.json"])
    assert [e["id"] for e in root["items"]] == ["DS-1"]


def test_strict_refresh_raises_after_writing_when_a_pub_collection_is_malformed(monkeypatch):
    store = _pub_refresh_store(monkeypatch, {"DS-1": _pub_coll_doc("DS-1"),
                                             "DS-2": _pub_coll_doc("DS-2", id="")})
    with pytest.raises(RuntimeError, match="malformed collection.json: ugs-publications/DS/DS-2"):
        stac.refresh_catalog(strict=True)
    assert f"{config.STAC_PREFIX}/catalog.json" in store
    assert f"{config.STAC_PREFIX}/ugs-publications/DS/items.json" in store


def test_build_catalog_series_filter():
    from unittest.mock import patch

    from ugs_warehouse.pubs.ingest import build_catalog

    with patch("ugs_warehouse.pubs.source.read_pubs") as mock_read, \
         patch("ugs_warehouse.pubs.source.read_attachments", return_value=[]), \
         patch("ugs_warehouse.pubs.ingest._ids_with_suffix", return_value=set()), \
         patch("ugs_warehouse.pubs.ingest._contents_by_sid", return_value={}), \
         patch("ugs_warehouse.pubs.ingest._threed_classes_by_sid", return_value={}), \
         patch("ugs_warehouse.pubs.ingest._overrides_by_sid", return_value={}), \
         patch("ugs_warehouse.pubs.ingest._build_search_corpus"), \
         patch("ugs_warehouse.pubs.ingest._unit_ids", return_value=set()), \
         patch("ugs_warehouse.pubs.ingest._mirrored_files", return_value=set()), \
         patch("ugs_warehouse.pubs.ingest._cog_headers", return_value={}), \
         patch("ugs_warehouse.pubs.ingest._read_vector_manifests", return_value=({}, {}, {})), \
         patch("ugs_warehouse.pubs.vectors.units_objects", return_value={}), \
         patch("ugs_warehouse.pubs.editions.footprint_rows", return_value=[]), \
         patch("ugs_warehouse.pubs.sink_stac.build_publication",
               return_value=({"_collection_path": "ugs-publications/DS/DS-1"}, [])) as mock_build, \
         patch("ugs_warehouse.pubs.ingest._published_items", return_value={}), \
         patch("ugs_warehouse.core.stac.attach_renders"), \
         patch("ugs_warehouse.core.stac.write_collection"), \
         patch("ugs_warehouse.core.styles.warm"), \
         patch("ugs_warehouse.core.stac.write_item"), \
         patch("ugs_warehouse.core.stac.refresh_catalog") as mock_refresh:

         mock_read.return_value = [
             {"series_id": "DS-8"},
             {"series_id": "OFR-12"},
             {"series_id": "DS-2"},
         ]

         count = build_catalog(series="DS", skip_refresh=True)

         assert count == 2
         assert mock_build.call_count == 2
         mock_refresh.assert_not_called()


def test_build_catalog_degrades_loudly_when_footprints_parquet_is_missing(capsys):
    """ALL-5954 Clinton review, FIX 1 (blocking): editions are an enhancement — a missing/unreadable
    footprints parquet must not abort the whole pub catalog rebuild. `editions.edition_graph`
    raising RuntimeError must be caught, warned loudly on stderr, and the build must still complete
    with every item carrying no edition info (edition=None), not blow up the run."""
    from unittest.mock import patch

    from ugs_warehouse.pubs.ingest import build_catalog

    with patch("ugs_warehouse.pubs.source.read_pubs") as mock_read, \
         patch("ugs_warehouse.pubs.source.read_attachments", return_value=[]), \
         patch("ugs_warehouse.pubs.ingest._ids_with_suffix", return_value=set()), \
         patch("ugs_warehouse.pubs.ingest._contents_by_sid", return_value={}), \
         patch("ugs_warehouse.pubs.ingest._threed_classes_by_sid", return_value={}), \
         patch("ugs_warehouse.pubs.ingest._overrides_by_sid", return_value={}), \
         patch("ugs_warehouse.pubs.ingest._build_search_corpus"), \
         patch("ugs_warehouse.pubs.ingest._unit_ids", return_value=set()), \
         patch("ugs_warehouse.pubs.ingest._mirrored_files", return_value=set()), \
         patch("ugs_warehouse.pubs.ingest._cog_headers", return_value={}), \
         patch("ugs_warehouse.pubs.ingest._read_vector_manifests", return_value=({}, {}, {})), \
         patch("ugs_warehouse.pubs.vectors.units_objects", return_value={}), \
         patch("ugs_warehouse.pubs.editions.footprint_rows",
               side_effect=RuntimeError("footprints missing")), \
         patch("ugs_warehouse.pubs.sink_stac.build_publication",
               return_value=({"_collection_path": "ugs-publications/DS/DS-1"}, [])) as mock_build, \
         patch("ugs_warehouse.pubs.ingest._published_items", return_value={}), \
         patch("ugs_warehouse.core.stac.attach_renders"), \
         patch("ugs_warehouse.core.stac.write_collection"), \
         patch("ugs_warehouse.core.styles.warm"), \
         patch("ugs_warehouse.core.stac.write_item"), \
         patch("ugs_warehouse.core.stac.refresh_catalog"):

         mock_read.return_value = [
             {"series_id": "DS-8"},
             {"series_id": "OFR-12"},
         ]

         count = build_catalog(skip_refresh=True)

         assert count == 2
         assert mock_build.call_count == 2
         assert all(c.kwargs["edition"] is None for c in mock_build.call_args_list)
         assert all(c.kwargs["mosaic_tier"] is None for c in mock_build.call_args_list)

         err = capsys.readouterr().err
         assert "WARNING" in err and "edition detection skipped" in err and "footprints missing" in err


def test_the_reduced_vector_manifest_carries_a_built_geopackage_only():
    from ugs_warehouse.pubs.ingest import _vector_manifest

    made = {"bytes": 5, "checksum": "1220ab", "version": 1, "inputs": "x"}
    assert _vector_manifest("M-1", {"layers": [], "geopackage": made})["geopackage"] == made
    assert "geopackage" not in _vector_manifest("M-1", {"layers": [], "geopackage": {"version": 1}})
    assert "geopackage" not in _vector_manifest("M-1", {"layers": []})


def test_read_vector_manifests_reads_the_authoritative_split():
    """_read_vector_manifests()[:2] must read pubs/vectors.py's per-series `_manifest.json`, the
    AUTHORITATIVE spatial-vs-table split — rather than guess spatial/table from label names."""
    from unittest.mock import patch

    from ugs_warehouse.pubs import vectors
    from ugs_warehouse.pubs.ingest import _read_vector_manifests

    manifest = {"spatial": ["geo__ContactsAndFaults"], "tables": ["geo__DescriptionOfMapUnits"]}
    paths = [
        f"{vectors.VECTORS_PREFIX}/M-100/geo__ContactsAndFaults.parquet",
        f"{vectors.VECTORS_PREFIX}/M-100/geo__DescriptionOfMapUnits.parquet",
        f"{vectors.VECTORS_PREFIX}/M-100/_manifest.json",
        f"{vectors.VECTORS_PREFIX}/DS-2/_manifest.json",  # unreadable — must not blow up the rest
    ]
    bodies = {f"{vectors.VECTORS_PREFIX}/M-100/_manifest.json": json.dumps(manifest).encode()}

    def get_bytes(path):
        if path not in bodies:
            raise FileNotFoundError(path)
        return bodies[path]

    with patch("ugs_warehouse.pubs.ingest.gcs.list_paths", return_value=paths), \
         patch("ugs_warehouse.pubs.ingest.gcs.get_bytes", side_effect=get_bytes):
        out, failed = _read_vector_manifests()[:2]

    # keyed by uppercased series_id, matching the other discovery maps
    assert out["M-100"] == {**manifest, "empty": [], "columns": {}, "relationships": [], "layers": {}}
    assert "DS-2" not in out
    assert "DS-2" in failed and "FileNotFoundError" in failed["DS-2"]


def test_read_vector_manifests_carries_each_tables_recorded_columns():
    """A manifest's per-layer `columns` (written by pubs/vectors.py) reach build_item, so a
    companion table's asset gets `table:columns` instead of none."""
    from unittest.mock import patch

    from ugs_warehouse.pubs import vectors
    from ugs_warehouse.pubs.ingest import _read_vector_manifests

    cols = [{"name": "MapUnit", "type": "string"}]
    manifest = {"spatial": [], "tables": ["geo__DescriptionOfMapUnits"],
                "layers": [{"label": "geo__DescriptionOfMapUnits", "spatial": False, "rows": 3,
                            "columns": cols}]}
    path = f"{vectors.VECTORS_PREFIX}/M-100/_manifest.json"

    with patch("ugs_warehouse.pubs.ingest.gcs.list_paths", return_value=[path]), \
         patch("ugs_warehouse.pubs.ingest.gcs.get_bytes", return_value=json.dumps(manifest).encode()):
        out, failed = _read_vector_manifests()[:2]

    assert out["M-100"]["columns"] == {"geo__DescriptionOfMapUnits": cols}


def test_read_vector_manifests_carries_each_layers_rows_and_bbox():
    from unittest.mock import patch

    from ugs_warehouse.pubs import vectors
    from ugs_warehouse.pubs.ingest import _read_vector_manifests

    manifest = {"spatial": ["geo__Faults"], "tables": [],
                "layers": [{"label": "geo__Faults", "spatial": True, "rows": 12,
                            "columns": [{"name": "geometry", "type": "geometry"}],
                            "geometry_types": ["LineString"], "bbox": [-112.0, 40.0, -111.0, 41.0],
                            "proj_code": "EPSG:26912", "proj_wkt2": "PROJCRS[...]"}]}
    path = f"{vectors.VECTORS_PREFIX}/M-100/_manifest.json"
    with patch("ugs_warehouse.pubs.ingest.gcs.list_paths", return_value=[path]), \
         patch("ugs_warehouse.pubs.ingest.gcs.get_bytes", return_value=json.dumps(manifest).encode()):
        out, failed = _read_vector_manifests()[:2]

    assert out["M-100"]["layers"] == {"geo__Faults": {
        "rows": 12, "bbox": [-112.0, 40.0, -111.0, 41.0], "geometry_types": ["LineString"],
        "proj_code": "EPSG:26912", "proj_wkt2": "PROJCRS[...]",
        "columns": [{"name": "geometry", "type": "geometry"}], "pmtiles_layer": None, "style": None,
        # A manifest written before sources were recorded gets one from the label.
        "source": "geo", "source_file": None}}


def test_read_vector_manifests_carries_each_layers_source_file_and_rejects_a_malformed_one():
    from unittest.mock import patch

    from ugs_warehouse.pubs import vectors
    from ugs_warehouse.pubs.ingest import _read_vector_manifests

    file = {"key": "appendix_a_excel", "title": "Appendix A - Excel", "path": "t.xlsx"}
    docs = {
        "M-100": {"spatial": [], "tables": ["t"], "layers": [
            {"label": "t", "spatial": False, "source_file": file}]},
        "M-101": {"spatial": [], "tables": ["t"], "layers": [
            {"label": "t", "spatial": False, "source_file": {"key": "k"}}]}}
    paths = {f"{vectors.VECTORS_PREFIX}/{sid}/_manifest.json": doc for sid, doc in docs.items()}
    with patch("ugs_warehouse.pubs.ingest.gcs.list_paths", return_value=list(paths)), \
         patch("ugs_warehouse.pubs.ingest.gcs.get_bytes",
               side_effect=lambda p: json.dumps(paths[p]).encode()):
        out, failed = _read_vector_manifests()[:2]

    assert out["M-100"]["layers"]["t"]["source_file"] == file
    assert "M-101" not in out and "malformed source_file" in failed["M-101"]


def test_read_vector_manifests_carries_relationships_and_each_layers_source():
    from unittest.mock import patch

    from ugs_warehouse.pubs import vectors
    from ugs_warehouse.pubs.ingest import _read_vector_manifests

    rel = {"origin": "geo__Polys", "origin_cols": ["MapUnit"], "destination": "geo__DMU",
           "destination_cols": ["MapUnit"], "detected_by": "inferred", "confidence": 100}
    good = {"spatial": ["geo__Polys"], "tables": ["geo__DMU"], "relationships": [rel],
            "layers": [{"label": "geo__Polys", "spatial": True, "kind": "layer", "source": "Geo"},
                       {"label": "geo__DMU", "spatial": False}]}
    bad = {**good, "relationships": [{**rel, "destination_cols": []}]}
    no_how = {**good, "relationships": [{k: v for k, v in rel.items() if k != "detected_by"}]}
    no_confidence = {**good, "relationships": [{k: v for k, v in rel.items() if k != "confidence"}]}
    bodies = {f"{vectors.VECTORS_PREFIX}/M-100/_manifest.json": json.dumps(good).encode(),
              f"{vectors.VECTORS_PREFIX}/M-101/_manifest.json": json.dumps(bad).encode(),
              f"{vectors.VECTORS_PREFIX}/M-102/_manifest.json": json.dumps(no_how).encode(),
              f"{vectors.VECTORS_PREFIX}/M-103/_manifest.json": json.dumps(no_confidence).encode()}
    with patch("ugs_warehouse.pubs.ingest.gcs.list_paths", return_value=list(bodies)), \
         patch("ugs_warehouse.pubs.ingest.gcs.get_bytes", side_effect=lambda p: bodies[p]):
        out, failed = _read_vector_manifests()[:2]

    assert out["M-100"]["relationships"] == [rel]
    layers = out["M-100"]["layers"]
    assert layers["geo__Polys"]["source"] == "Geo"
    assert layers["geo__DMU"]["source"] == "geo"  # not recorded: from the label
    # A recorded kind is not carried: build_publication derives it from what it publishes.
    assert "kind" not in layers["geo__Polys"]
    # A malformed relationship fails its publication rather than publishing a broken join.
    assert "M-101" not in out and "malformed relationship" in failed["M-101"]
    # Without `detected_by` an inferred join would publish as declared; inferred needs a confidence.
    assert {"M-102", "M-103"} <= set(failed) and not {"M-102", "M-103"} & set(out)


def test_read_vector_manifests_carries_a_layers_pmtiles_only_when_built():
    from unittest.mock import patch

    from ugs_warehouse.pubs import vectors
    from ugs_warehouse.pubs.ingest import _read_vector_manifests

    manifest = {"spatial": ["a", "b"], "tables": [],
                "layers": [{"label": "a", "spatial": True, "rows": 1, "pmtiles": True, "pmtiles_layer": "a"},
                           {"label": "b", "spatial": True, "rows": 1, "pmtiles_layer": "b"}]}
    path = f"{vectors.VECTORS_PREFIX}/M-100/_manifest.json"
    with patch("ugs_warehouse.pubs.ingest.gcs.list_paths", return_value=[path]), \
         patch("ugs_warehouse.pubs.ingest.gcs.get_bytes", return_value=json.dumps(manifest).encode()):
        out, _ = _read_vector_manifests()[:2]

    assert out["M-100"]["layers"]["a"]["pmtiles_layer"] == "a"
    assert out["M-100"]["layers"]["b"]["pmtiles_layer"] is None


def test_read_vector_manifests_skips_a_non_object_manifest(capsys):
    """A manifest that is valid JSON but not an object (`null`, a list, a bare string — a partial
    or corrupt write) must not crash discovery for every other pub. `.get()` on a non-dict raises
    AttributeError; that has to land inside the same try/except as the read, or one bad manifest
    takes down the whole build_catalog run instead of just costing its own pub the vector assets.

    The swallow must still be visible, though: ALL-5913 final-review fail-loud fix wants the bad
    manifest's path named on stderr so a corrupt (vs merely absent) manifest isn't a silent no-op.
    """
    from unittest.mock import patch

    from ugs_warehouse.pubs import vectors
    from ugs_warehouse.pubs.ingest import _read_vector_manifests

    good = {"spatial": ["geo__ContactsAndFaults"], "tables": []}
    bad_path = f"{vectors.VECTORS_PREFIX}/DS-9/_manifest.json"
    paths = [f"{vectors.VECTORS_PREFIX}/M-100/_manifest.json", bad_path]
    bodies = {
        f"{vectors.VECTORS_PREFIX}/M-100/_manifest.json": json.dumps(good).encode(),
        bad_path: b"null",
    }

    with patch("ugs_warehouse.pubs.ingest.gcs.list_paths", return_value=paths), \
         patch("ugs_warehouse.pubs.ingest.gcs.get_bytes", side_effect=lambda p: bodies[p]):
        out, failed = _read_vector_manifests()[:2]  # must return, not raise

    assert out["M-100"] == {**good, "empty": [], "columns": {}, "relationships": [],
                            "layers": {}}  # unaffected by the sibling's bad manifest
    assert "DS-9" not in out  # not crashed on
    assert bad_path in failed["DS-9"]  # reported to the caller
    assert bad_path in capsys.readouterr().err  # and named on stderr


def _build_catalog_patches(stack, manifests, pubs, written_items, written_colls, failed=None):
    from unittest.mock import patch

    for target, kw in [
        ("ugs_warehouse.pubs.source.read_pubs", {"return_value": pubs}),
        ("ugs_warehouse.pubs.source.read_attachments", {"return_value": []}),
        ("ugs_warehouse.pubs.ingest._ids_with_suffix", {"return_value": set()}),
        ("ugs_warehouse.pubs.ingest._contents_by_sid", {"return_value": {}}),
        ("ugs_warehouse.pubs.ingest._threed_classes_by_sid", {"return_value": {}}),
        ("ugs_warehouse.pubs.ingest._overrides_by_sid", {"return_value": {}}),
        ("ugs_warehouse.pubs.ingest._build_search_corpus", {}),
        ("ugs_warehouse.pubs.ingest._unit_ids", {"return_value": {"DS-8"}}),
        ("ugs_warehouse.pubs.ingest._mirrored_files", {"return_value": set()}),
        ("ugs_warehouse.pubs.ingest._cog_headers", {"return_value": {}}),
        ("ugs_warehouse.pubs.ingest._read_vector_manifests", {"return_value": (manifests, failed or {}, {})}),
        ("ugs_warehouse.pubs.vectors.units_objects", {"return_value": {}}),
        ("ugs_warehouse.pubs.editions.footprint_rows", {"return_value": []}),
        ("ugs_warehouse.core.stac.prior_collection_field", {"return_value": None}),
        ("ugs_warehouse.core.stac.prior_property", {"return_value": None}),
        ("ugs_warehouse.core.stac.attach_renders", {}),
        ("ugs_warehouse.core.styles.warm", {}),
        ("ugs_warehouse.core.stac.write_item", {"side_effect": written_items.append}),
        ("ugs_warehouse.core.stac.write_collection",
         {"side_effect": lambda c, children: written_colls.append((c, children))}),
        ("ugs_warehouse.core.stac.refresh_catalog", {}),
    ]:
        stack.enter_context(patch(target, **kw))


def test_build_catalog_writes_a_collection_and_items_per_publication():
    from contextlib import ExitStack

    from ugs_warehouse.pubs.ingest import build_catalog

    cols = [{"name": "MapUnit", "type": "string"}]
    manifests = {"DS-8": {"spatial": ["geo__ContactsAndFaults", "units"], "tables": ["geo__DescriptionOfMapUnits"],
                          "columns": {"geo__DescriptionOfMapUnits": cols},
                          "layers": {"geo__ContactsAndFaults": {"rows": 5, "bbox": [-112.0, 40.0, -111.0, 41.0],
                                                                "proj_code": "EPSG:26912"}}}}
    written_items, written_colls = [], []
    with ExitStack() as stack:
        _build_catalog_patches(stack, manifests, [{"series_id": "DS-8"}, {"series_id": "OFR-12"}],
                               written_items, written_colls)
        assert build_catalog(skip_refresh=True) == 2

    colls = {c["id"]: n for c, n in written_colls}
    assert colls == {"DS-8": 4, "OFR-12": 0}  # OFR-12 has no data: a collection with no items
    by_id = {it["id"]: it for it in written_items}
    assert set(by_id) == {"DS-8__geo__ContactsAndFaults", "DS-8__geo__DescriptionOfMapUnits",
                          "DS-8_units", "DS-8__units"}  # a `units` layer never meets the units item
    assert by_id["DS-8__geo__ContactsAndFaults"]["properties"]["proj:code"] == "EPSG:26912"
    assert by_id["DS-8__geo__DescriptionOfMapUnits"]["assets"]["data"]["table:columns"] == cols


def test_build_catalog_stamps_file_meta_on_the_collection_and_its_items():
    from contextlib import ExitStack
    from unittest.mock import patch

    from ugs_warehouse.core import gcs
    from ugs_warehouse.pubs import vectors
    from ugs_warehouse.pubs.ingest import build_catalog

    manifests = {"DS-8": {"spatial": ["geo__Faults"], "tables": [], "layers": {}}}
    cover, layer = identity.pub_cover_object("DS-8"), f"{vectors.VECTORS_PREFIX}/DS-8/geo__Faults.parquet"
    index = {cover: gcs.FileMeta(4, "1220c0"), layer: gcs.FileMeta(6, "1220ff")}
    written_items, written_colls = [], []
    with ExitStack() as stack:
        _build_catalog_patches(stack, manifests, [{"series_id": "DS-8"}], written_items, written_colls)
        stack.enter_context(patch("ugs_warehouse.pubs.ingest._image_ids", return_value=(set(), {"DS-8"})))
        stack.enter_context(patch("ugs_warehouse.pubs.ingest._file_meta_index", return_value=index))
        assert build_catalog(skip_refresh=True) == 1

    (coll, _), = written_colls
    assert coll["assets"]["thumbnail"]["file:checksum"] == "1220c0"
    assert stac.FILE_EXT in coll["stac_extensions"]
    data = next(it for it in written_items if it["id"] == "DS-8__geo__Faults")["assets"]["data"]
    assert (data["file:size"], data["file:checksum"]) == (6, "1220ff")


def test_a_publication_with_an_unreadable_manifest_fails_and_keeps_its_items(monkeypatch):
    from contextlib import ExitStack

    from ugs_warehouse.core import config
    from ugs_warehouse.pubs import ingest

    base = f"{config.STAC_PREFIX}/ugs-publications/DS/DS-8"
    live = {f"{base}/collection.json", f"{base}/DS-8__geo__Faults/DS-8__geo__Faults.json",
            f"{base}/DS-8__geo__Units/DS-8__geo__Units.json"}
    deleted: list[str] = []
    monkeypatch.setattr(ingest.gcs, "delete", lambda p: (deleted.append(p), live.discard(p)))
    monkeypatch.setattr(ingest.gcs, "list_paths", lambda root: sorted(p for p in live if p.startswith(root)))
    written_items, written_colls = [], []
    with ExitStack() as stack:
        _build_catalog_patches(stack, {}, [{"series_id": "DS-8"}, {"series_id": "OFR-12"}],
                               written_items, written_colls,
                               failed={"DS-8": "unreadable vector manifest x: ValueError: bad"})
        with pytest.raises(RuntimeError, match="DS-8"):
            ingest.build_catalog(skip_refresh=True)

    assert deleted == [] and len(live) == 3  # nothing pruned
    assert [c["id"] for c, _ in written_colls] == ["OFR-12"]  # DS-8 wrote nothing
    assert not any(it["id"].startswith("DS-8") for it in written_items)


def test_build_catalog_keeps_writing_after_one_publication_fails(capsys):
    from contextlib import ExitStack
    from unittest.mock import patch

    from ugs_warehouse.pubs import sink_stac
    from ugs_warehouse.pubs.ingest import build_catalog

    real = sink_stac.build_publication

    def flaky(p, *a, **kw):
        if p["series_id"] == "DS-8":
            raise ValueError("boom")
        return real(p, *a, **kw)

    written_items, written_colls = [], []
    with ExitStack() as stack:
        _build_catalog_patches(stack, {}, [{"series_id": "DS-8"}, {"series_id": "OFR-12"}],
                               written_items, written_colls)
        stack.enter_context(patch("ugs_warehouse.pubs.sink_stac.build_publication", side_effect=flaky))
        with pytest.raises(RuntimeError, match="DS-8"):
            build_catalog(skip_refresh=True)

    assert [c["id"] for c, _ in written_colls] == ["OFR-12"]  # the healthy pub still landed
    err = capsys.readouterr().err
    assert "FAILED DS-8" in err and "boom" in err


def test_build_catalog_prints_failed_pubs_before_the_refresh_reports_their_orphans(capsys):
    """DS-8's items land but its collection write fails, so the strict refresh reports an orphan;
    the FAILED line with the cause still prints, and the one error names both."""
    from contextlib import ExitStack
    from unittest.mock import patch

    from ugs_warehouse.core import stac as core_stac
    from ugs_warehouse.pubs.ingest import build_catalog

    real_refresh, real_write_item, real_write_coll = (
        core_stac.refresh_catalog, core_stac.write_item, core_stac.write_collection)

    def write_coll(c, children):
        if c["id"] == "DS-8":
            raise OSError("collection write refused")
        return real_write_coll(c, children=children)

    manifests = {"DS-8": {"spatial": ["geo__Faults"], "tables": [], "layers": {}}}
    with ExitStack() as stack:
        _build_catalog_patches(stack, manifests, [{"series_id": "DS-8"}, {"series_id": "OFR-12"}], [], [])
        stack.enter_context(patch("ugs_warehouse.core.stac.write_item", real_write_item))
        stack.enter_context(patch("ugs_warehouse.core.stac.write_collection", side_effect=write_coll))
        stack.enter_context(patch("ugs_warehouse.core.stac.refresh_catalog", real_refresh))
        with pytest.raises(RuntimeError) as exc:
            build_catalog()

    err = capsys.readouterr().err
    assert "FAILED DS-8: OSError: collection write refused" in err
    assert "DS-8" in str(exc.value)
    assert "publication items with no collection.json: ugs-publications/DS/DS-8" in str(exc.value)


def _catalog_run(pubs):
    from contextlib import ExitStack

    from ugs_warehouse.pubs.ingest import build_catalog

    items, colls = [], []
    with ExitStack() as stack:
        _build_catalog_patches(stack, {}, pubs, items, colls)
        try:
            n, err = build_catalog(skip_refresh=True), None
        except RuntimeError as e:
            n, err = None, e
    return n, err, [c["id"] for c, _ in colls]


def test_build_catalog_gives_a_doi_only_to_the_registered_publications():
    from contextlib import ExitStack

    from ugs_warehouse.pubs.ingest import build_catalog

    items, colls = [], []
    with ExitStack() as stack:  # the Crossref stub (conftest) lists only OFR-784DM
        _build_catalog_patches(stack, {}, [{"series_id": "OFR-784DM"}, {"series_id": "MD-71"}], items, colls)
        build_catalog(skip_refresh=True)
    by_id = {c["id"]: c for c, _ in colls}
    assert by_id["OFR-784DM"]["sci:doi"] == "10.34191/OFR-784DM"
    assert "sci:doi" not in by_id["MD-71"]


def test_build_catalog_writes_a_row_repeated_verbatim_once():
    n, err, written = _catalog_run([{"series_id": "C-1"}, {"series_id": "C-1"}])
    assert err is None and n == 1 and written == ["C-1"]


def test_build_catalog_skips_only_the_pubs_that_share_a_collection_path_and_fails_the_run():
    n, err, written = _catalog_run([{"series_id": "A B"}, {"series_id": "A-B"}, {"series_id": "C-1"}])
    assert written == ["C-1"]  # the others still land
    assert n is None and "2 publication(s) failed: ['A B', 'A-B']" in str(err)


def test_list_series(capsys):
    from unittest.mock import patch

    from ugs_warehouse.pubs.ingest import list_series

    with patch("ugs_warehouse.pubs.source.read_pubs") as mock_read:
         mock_read.return_value = [
             {"series_id": "DS-8"},
             {"series_id": "OFR-12"},
             {"series_id": "DS-2"},
         ]
         rc = list_series()
         assert rc == 0
         captured = capsys.readouterr()
         assert "Discovered series codes:" in captured.out
         assert "DS" in captured.out
         assert "OFR" in captured.out


def test_root_doc_carries_a_title(monkeypatch):
    """Without this a STAC Browser shows the bare id at the top of the tree."""
    monkeypatch.setattr(stac.config, "CATALOG_TITLE", "Utah Geological Survey data warehouse")
    assert stac._root_doc([])["title"] == "Utah Geological Survey data warehouse"


def test_collection_doc_titles_its_item_links():
    """Without titles, listing a collection is an N+1 fetch just to learn item names."""
    doc = stac._collection_doc(
        "hazards", "ugs-serving-topics/hazards", ["qfaults", "landslides"],
        item_titles={"qfaults": "Quaternary Faults"},
    )
    items = {lnk["href"]: lnk for lnk in doc["links"] if lnk["rel"] == "item"}
    assert items["./qfaults/qfaults.json"]["title"] == "Quaternary Faults"
    # A failed fetch has no title: the link falls back to the id, since Portolan requires one.
    assert items["./landslides/landslides.json"]["title"] == "landslides"


def test_pub_keywords_are_a_list():
    """`keywords` is a list in STAC. The source hands over one `;`-separated blob."""
    raw = "Geology; Summit County; Maps\nGeology; Tooele, Utah; Maps"
    coll, _ = _publication({"series_id": "DS-8", "pub_name": "Test Pub", "series": "DS", "keywords": raw})

    # Deduped, and a comma inside a heading stays inside it.
    assert coll["keywords"] == ["Geology", "Summit County", "Maps", "Tooele, Utah"]


def test_pub_collection_omits_the_fields_the_source_left_empty():
    """An empty string says nothing an absent key does not. A pub with no subjects must carry no
    keywords, and one with no citation falls back to its title for the required description."""
    coll, _ = _publication({"series_id": "DS-8", "pub_name": "Test Pub", "series": "DS",
                            "keywords": "  ; \n", "full_citation": ""})

    for absent in ("keywords", "ugs:scale", "ugs:author"):
        assert absent not in coll, absent
    assert coll["description"] == "Test Pub"
    assert coll["ugs:series"] == "DS"   # a value the source did give still lands


def test_pub_collection_emits_edition_version_and_supersession_links():
    edition = {
        "version": "2005", "deprecated": True,
        "predecessor_href": None,
        "successor_href": "https://maps-assets.geology.utah.gov/warehouse/stac/"
                          "ugs-publications/M/M-233/collection.json",
    }
    coll, _ = _publication({"series_id": "M-159", "pub_name": "Old Ed", "series": "M", "pub_year": "1980"},
                           edition=edition)
    assert coll["version"] == "2005"
    assert coll["deprecated"] is True
    assert stac.VERSION_EXT in coll["stac_extensions"]
    succ = [lnk for lnk in coll["links"] if lnk["rel"] == "successor-version"]
    assert succ and succ[0]["href"].endswith("/M-233/collection.json")
    assert succ[0]["type"] == "application/json"
    assert not [lnk for lnk in coll["links"] if lnk["rel"] == "predecessor-version"]


def _build(p, **kw):
    return _publication(p, **kw)


def _plate_links(coll, items):
    """The plate's links: on its Item, or on the Collection when the plate is the only data file."""
    plate = next((it for it in items if it["id"].endswith("_plate")), None)
    return (plate or coll)["links"]


def test_cog_map_links_to_its_portal_layer_mosaic():
    # The tier is the mosaic's identity, not pub metadata: a COG map carries no `ugs:scale_tier`,
    # only its raw `ugs:scale`, and reaches its tier via a `rel:related` link from its plate Item.
    coll, items = _build({"series_id": "GQ-968", "series": "GQ", "pub_scale": "1:24,000"},
                         has_cog=True, mosaic_tier="24k")
    assert "ugs:scale_tier" not in coll
    assert coll["ugs:scale"] == "1:24,000"   # raw scale stays as per-publication metadata
    rel = [lnk for lnk in _plate_links(coll, items) if lnk["rel"] == "related"]
    assert len(rel) == 1
    assert rel[0]["href"].endswith("/ugs-geologic-maps/geologic-maps-24k/geologic-maps-24k.json")

    # A 1:62,500 30' x 60' map is in the intermediate layer, whatever its scale says.
    coll, items = _build({"series_id": "M-254DM", "series": "M", "pub_scale": "1:62,500"},
                         has_cog=True, mosaic_tier="100k")
    rel = [lnk for lnk in _plate_links(coll, items) if lnk["rel"] == "related"]
    assert len(rel) == 1 and rel[0]["href"].endswith("/geologic-maps-100k/geologic-maps-100k.json")
    assert "intermediate-scale" in rel[0]["title"]

    # COG map in no tiered layer (irregular, or no footprint): no mosaic, so no member link.
    coll, items = _build({"series_id": "M-1", "series": "M", "pub_scale": "1:50,000"},
                         has_cog=True, mosaic_tier=None)
    assert not [lnk for lnk in _plate_links(coll, items) if lnk["rel"] == "related"]

    # non-COG pub: no plate Item, so nothing to stitch into a mosaic.
    _, items = _build({"series_id": "OFR-5", "series": "OFR", "pub_scale": "1:500,000"},
                      has_cog=False, mosaic_tier="500k")
    assert not items


def test_deprecated_edition_drops_the_mosaic_related_link():
    """A deprecated edition (superseded per the quad edition graph, e.g. GQ-852 superseded by
    M-296DM) must NOT carry a `related` link into the mosaic — the `--editions current` default
    drops superseded editions before stitching, so the link would otherwise claim membership in a
    mosaic whose own `derived_from` omits it (catalog self-contradiction)."""
    def mosaic_links(**kw):
        coll, items = _build(**kw)
        return [lnk for lnk in _plate_links(coll, items)
                if lnk["rel"] == "related" and "geologic-maps-" in lnk["href"]]

    assert not mosaic_links(p={"series_id": "GQ-852", "series": "GQ", "pub_scale": "1:24,000"},
                            has_cog=True, mosaic_tier="24k",
                            edition={"deprecated": True, "version": "1971"})

    # no edition info at all -> not known to be superseded -> still current -> keeps the link.
    assert len(mosaic_links(p={"series_id": "M-296DM", "series": "M", "pub_scale": "1:24,000"},
                            has_cog=True, mosaic_tier="24k", edition=None)) == 1

    # explicitly current (not deprecated) -> keeps the link too.
    assert len(mosaic_links(p={"series_id": "M-296DM", "series": "M", "pub_scale": "1:24,000"},
                            has_cog=True, mosaic_tier="24k",
                            edition={"deprecated": False, "version": "2022"})) == 1


def test_deprecated_edition_emits_a_latest_version_link():
    """A deprecated publication must link forward to the CURRENT edition (not just its immediate
    successor) via the Versioning Indicators `latest-version` rel, so a reader landing on an old
    edition can jump straight to the newest one."""
    edition = {
        "version": "1971", "deprecated": True,
        "predecessor_href": None,
        "successor_href": "https://maps-assets.geology.utah.gov/warehouse/stac/"
                          "ugs-publications/OFR/OFR-677/collection.json",
        "latest_href": "https://maps-assets.geology.utah.gov/warehouse/stac/"
                       "ugs-publications/M/M-296DM/collection.json",
    }
    coll, _ = _build({"series_id": "GQ-852", "pub_name": "Old Ed", "series": "GQ", "pub_year": "1971"},
                     edition=edition)
    latest = [lnk for lnk in coll["links"] if lnk["rel"] == "latest-version"]
    assert len(latest) == 1
    assert latest[0]["href"].endswith("/M-296DM/collection.json")
    assert latest[0]["type"] == "application/json"

    # the current (latest) edition itself carries no latest-version link (no self-link).
    coll, _ = _build({"series_id": "M-296DM", "pub_name": "New Ed", "series": "M", "pub_year": "2022"},
                     edition={"version": "2022", "deprecated": False, "predecessor_href": None,
                              "successor_href": None, "latest_href": None})
    assert not [lnk for lnk in coll["links"] if lnk["rel"] == "latest-version"]


def test_pub_collection_id_is_safe_in_a_path():
    """The id is a directory name and the tail of every link to the collection, so a space in it
    made the collection's own self link, and its item links unresolvable."""
    assert pubs_sink.item_id_for("Geologic map of Utah") == "Geologic-map-of-Utah"
    assert pubs_sink.item_id_for("557.92 UT1CO") == "557.92-UT1CO"
    # Already safe ids are untouched, trailing punctuation included: `~` and `-` are unreserved.
    assert pubs_sink.item_id_for("OF-70-234~2") == "OF-70-234~2"
    assert pubs_sink.item_id_for("PI-") == "PI-"

    coll, _ = _publication({"series_id": "Geologic map of Utah", "series": "GEOLOGIC"})

    assert coll["id"] == "Geologic-map-of-Utah"
    assert coll["ugs:series_id"] == "Geologic map of Utah"  # the source string survives
    assert coll["_collection_path"].endswith("/Geologic-map-of-Utah")
    assert all(" " not in lk["href"] for lk in coll["links"])


def test_pub_href_drops_undefined_and_upgrades_ugspub_to_https():
    """`undefined` reached the database as text and resolved to an asset that 404s by
    construction. ugspub answers 303 to https, and a page served over https cannot fetch a
    plaintext asset."""
    assert pubs_sink.href("undefined") is None
    assert pubs_sink.href("  ") is None
    assert pubs_sink.href("http://ugspub.nr.utah.gov/publications/ofr/OFR-1.pdf") \
        == "https://ugspub.nr.utah.gov/publications/ofr/OFR-1.pdf"
    # Any host we run, not just ugspub — a UGS web app was still published over http.
    assert pubs_sink.href("http://geology.utah.gov/apps/tour/index.html") \
        == "https://geology.utah.gov/apps/tour/index.html"
    # A third-party host is left alone: assuming TLS somewhere we do not operate can break a link
    # that works. `wp.me` is the live example, and it is 404 on both schemes anyway.
    assert pubs_sink.href("http://wp.me/P5HpmR-1ys") == "http://wp.me/P5HpmR-1ys"
    # A bare filename still resolves against the publications host, and other hosts are left alone.
    assert pubs_sink.href("ofr/OFR-1.pdf") == pubs_sink.UGSPUB + "ofr/OFR-1.pdf"
    assert pubs_sink.href("https://example.org/x.pdf") == "https://example.org/x.pdf"


def test_pub_media_types_name_the_format():
    """An unmapped extension falls back to application/octet-stream, which tells a client nothing.
    353 mining-district scans and every spreadsheet were published that way."""
    assert pubs_sink.media_type("https://ugspub.nr.utah.gov/publications/uranium_data/MD01037.tif") == "image/tiff"
    assert pubs_sink.media_type("x/y.kmz") == "application/vnd.google-earth.kmz"
    assert pubs_sink.media_type("x/y.htm") == "text/html"
    # .xlsx claimed the .xls type, which is a different format with a different reader.
    assert pubs_sink.media_type("x/y.xlsx") == \
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert pubs_sink.media_type("x/y.xls") == "application/vnd.ms-excel"
    # A query string never made it into the extension, and an unknown one still falls back.
    assert pubs_sink.media_type("x/y.pdf?v=2") == "application/pdf"
    assert pubs_sink.media_type("https://www.youtube.com/watch?v=abc") == "application/octet-stream"


def test_cog_assets_keep_the_cloud_optimized_media_type():
    """`.tif` maps to image/tiff for the publisher's scans. A COG we produced sets its type on the
    asset directly, so the mapping must not reach it — the profile parameter is what a client reads
    to know it can range-request the file."""
    _, items = _publication({"series_id": "M-100", "series": "M"}, has_cog=True, has_units=True)

    plate = next(it for it in items if it["id"].endswith("_plate"))
    assert plate["assets"]["cog"]["type"] == pubs_sink.COG_MIME
    assert "cloud-optimized" in plate["assets"]["cog"]["type"]


def test_pub_exposes_all_vector_layers_and_companion_tables_as_items():
    """pubs/vectors.py extracts every GDB layer and GeMS companion table to Parquet on GCS; each
    one is its own Item with a `data` asset, so a client can discover and fetch any of them."""
    _, items = _publication(
        {"series_id": "M-100", "series": "M"},
        vector_layers=["gems__ContactsAndFaults", "gems__MapUnitPolys"],
        companion_tables=[{"label": "gems__DescriptionOfMapUnits",
                           "columns": [{"name": "MapUnit"}, {"name": "Age"}]}],
    )
    by_id = {it["id"]: it for it in items}
    faults = by_id["M-100__gems__ContactsAndFaults"]["assets"]["data"]
    assert faults["href"].endswith("geolmap/vectors/M-100/gems__ContactsAndFaults.parquet")
    assert faults["type"] == pubs_sink.PARQUET_MIME
    assert faults["roles"] == ["data"]
    assert "M-100__gems__MapUnitPolys" in by_id  # the 2nd vector_layers entry produced an item too
    dmu_item = by_id["M-100__gems__DescriptionOfMapUnits"]
    dmu = dmu_item["assets"]["data"]
    assert dmu["href"].endswith("geolmap/vectors/M-100/gems__DescriptionOfMapUnits.parquet")
    assert dmu["type"] == pubs_sink.PARQUET_MIME
    assert dmu["roles"] == ["data"]
    assert dmu["table:columns"] == [{"name": "MapUnit"}, {"name": "Age"}]
    assert pubs_sink.stac.TABLE_EXT in dmu_item["stac_extensions"]


def test_raster_collection_borrows_its_newest_scene_thumbnail(monkeypatch):
    """PTL-VIZ-001 wants a thumbnail on a geospatial collection. A raster collection's items are
    scenes of one dataset, so a scene's preview represents it; the newest one, so the preview
    tracks what was published last rather than whichever id sorts first."""
    store = _mem_gcs(monkeypatch)
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])
    for iid, dt in (("browns_hole_2023", "2023-01-01T00:00:00Z"),
                    ("fort_douglas_2024", "2024-01-01T00:00:00Z")):
        stac.write_item(stac.build_item(
            item_id=iid, collection="geolmap_24k_series",
            collection_path="ugs-rasters/geolmap_24k_series",
            geometry=stac.bbox_polygon([0, 1, 2, 3]), bbox=[0, 1, 2, 3], datetime_iso=dt,
            properties={"title": f"Map {iid}"},
            assets={"cog": {"href": f"https://x/{iid}.tif", "type": config.COG_MIME,
                            "roles": ["data", "visual"]},
                    "thumbnail": {"href": f"https://x/{iid}.png", "type": "image/png",
                                  "roles": ["thumbnail"]}}))
    stac.refresh_catalog()

    coll = json.loads(store[f"{config.STAC_PREFIX}/ugs-rasters/geolmap_24k_series/collection.json"])
    assert coll["assets"]["thumbnail"]["href"] == "https://x/fort_douglas_2024.png"
    assert coll["assets"]["thumbnail"]["roles"] == ["thumbnail"]
    # Named for the scene it came from, so nobody mistakes it for a rendering of the whole series.
    assert coll["assets"]["thumbnail"]["title"] == "Preview: Map fort_douglas_2024"


def test_a_serving_topic_collection_borrows_no_thumbnail(monkeypatch):
    """A dbt schema holds unrelated layers. One layer's preview would misrepresent the rest, so the
    rule stops at raster collections — see #257."""
    store = _mem_gcs(monkeypatch)
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])
    stac.write_item(stac.build_item(
        item_id="hazards_qfaults", collection="hazards",
        collection_path="ugs-serving-topics/hazards",
        geometry=stac.bbox_polygon([0, 1, 2, 3]), bbox=[0, 1, 2, 3],
        datetime_iso="2026-01-01T00:00:00Z", properties={"title": "Quaternary Faults"},
        assets={"thumbnail": {"href": "https://x/q.png", "type": "image/png",
                              "roles": ["thumbnail"]}}))
    stac.refresh_catalog()

    coll = json.loads(store[f"{config.STAC_PREFIX}/ugs-serving-topics/hazards/collection.json"])
    assert "thumbnail" not in coll["assets"]
    assert coll["assets"]["items"]["roles"] == ["collection-mirror"]


def test_a_raster_collection_with_no_scene_thumbnails_omits_the_key(monkeypatch):
    store = _mem_gcs(monkeypatch)
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])
    stac.write_item(stac.build_item(
        item_id="bare_scene", collection="slope", collection_path="ugs-rasters/slope",
        geometry=stac.bbox_polygon([0, 1, 2, 3]), bbox=[0, 1, 2, 3],
        datetime_iso="2026-01-01T00:00:00Z", properties={},
        assets={"cog": {"href": "https://x/b.tif", "type": config.COG_MIME, "roles": ["data"]}}))
    stac.refresh_catalog()

    coll = json.loads(store[f"{config.STAC_PREFIX}/ugs-rasters/slope/collection.json"])
    # No scene thumbnail to borrow, but the mirror is derived from the items themselves.
    assert "thumbnail" not in coll["assets"]
    assert coll["assets"]["items"]["roles"] == ["collection-mirror"]


def test_raster_collection_publishes_an_item_mirror(monkeypatch):
    """PTL-MIR-001. One range request answers what one HTTP fetch per scene answered before, and
    the mirror is rebuilt from the same items the collection doc is, so the two cannot drift."""
    duckdb = pytest.importorskip("duckdb")
    try:
        con = duckdb.connect()
        con.execute("INSTALL spatial; LOAD spatial;")
        con.close()
    except duckdb.Error as e:
        pytest.skip(f"spatial extension unavailable: {e}")

    store = _mem_gcs(monkeypatch)
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])
    for iid, dt, bbox in (("scene_a", "2023-01-01T00:00:00Z", [-114.0, 37.0, -113.0, 38.0]),
                          ("scene_b", "2024-01-01T00:00:00Z", [-112.0, 40.0, -111.0, 41.0])):
        stac.write_item(stac.build_item(
            item_id=iid, collection="geolmap_24k_series",
            collection_path="ugs-rasters/geolmap_24k_series",
            geometry=stac.bbox_polygon(bbox), bbox=bbox, datetime_iso=dt,
            properties={"title": iid.title()},
            assets={"cog": {"href": f"https://x/{iid}.tif", "type": config.COG_MIME,
                            "roles": ["data", "visual"]}}))
    stac.refresh_catalog()

    path = f"{config.STAC_PREFIX}/ugs-rasters/geolmap_24k_series/items.parquet"
    assert path in store, "no items.parquet written"

    coll = json.loads(store[f"{config.STAC_PREFIX}/ugs-rasters/geolmap_24k_series/collection.json"])
    mirror = coll["assets"]["items"]
    assert mirror["type"] == config.PARQUET_MIME
    assert mirror["roles"] == ["collection-mirror"]
    assert mirror["href"].endswith("/ugs-rasters/geolmap_24k_series/items.parquet")
    # The registration is the whole requirement; the spec defines no rel:"items" link for it.
    assert mirror["file:size"] > 0

    # One row per item, carrying the fields a client filters on.
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        local = f"{tmp}/items.parquet"
        with open(local, "wb") as fh:
            fh.write(store[path])
        con = duckdb.connect()
        con.execute("LOAD spatial;")
        rows = con.execute(
            f"SELECT id, bbox.xmin, datetime, ST_GeometryType(geometry) FROM '{local}' ORDER BY id"
        ).fetchall()
        con.close()

    assert [r[0] for r in rows] == ["scene_a", "scene_b"]
    assert rows[0][1] == -114.0                    # bbox struct, not the raw array
    assert rows[0][3] == "POLYGON"                 # geometry hydrated, queryable
    assert rows[0][2] is not None                  # properties are top-level columns


def test_a_mirror_is_not_written_for_items_without_geometry(monkeypatch):
    """A row that cannot be queried spatially is worse than an absent one."""
    from ugs_warehouse.core import item_mirror

    aspatial = [{"id": "x", "collection": "c", "geometry": None, "properties": {}}]
    assert item_mirror.write("ugs-rasters/none", aspatial) is None
    assert item_mirror.asset("ugs-rasters/none", None) == {}


def test_every_node_gets_a_readme_and_agents_file(monkeypatch):
    """PTL-FIL-001/002/003: both files beside every catalog and collection, and linked from the
    JSON. The link and the file are written by the same refresh — a link without its file is a
    broken link, which is what `refresh_catalog` rebuilding the links from scratch would cause."""
    store = _mem_gcs(monkeypatch)
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])
    stac.write_item(stac.build_item(
        item_id="DS-8", collection="DS", collection_path="ugs-rasters/DS",
        geometry=stac.bbox_polygon([0, 1, 2, 3]), bbox=[0, 1, 2, 3],
        datetime_iso="2026-01-01T00:00:00Z", properties={"title": "A publication"},
        assets={"data": {"href": "https://x/a.parquet", "type": config.PARQUET_MIME,
                         "roles": ["data"]}}))
    stac.refresh_catalog()
    p = config.STAC_PREFIX

    for node in ("", "/ugs-rasters", "/ugs-rasters/DS"):
        assert f"{p}{node}/README.md" in store, node
        assert f"{p}{node}/AGENTS.md" in store, node

    coll = json.loads(store[f"{p}/ugs-rasters/DS/collection.json"])
    rels = {lk["rel"]: lk for lk in coll["links"]}
    assert rels["describedby"]["href"] == "./README.md"
    assert rels["describedby"]["type"] == "text/markdown"
    assert rels["agents"]["href"] == "./AGENTS.md"


def test_the_readme_carries_what_the_rule_asks_for(monkeypatch):
    """PTL-FIL-004/005: a title heading, and the license and provenance in the prose rather than
    only in the JSON."""
    store = _mem_gcs(monkeypatch)
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])
    stac.write_item(stac.build_item(
        item_id="t", collection="hazards", collection_path="ugs-serving-topics/hazards",
        geometry=stac.bbox_polygon([-114, 37, -109, 42]), bbox=[-114, 37, -109, 42],
        datetime_iso="2026-01-01T00:00:00Z", properties={"title": "Quaternary Faults"},
        assets={"pmtiles": {"href": "https://x/t.pmtiles", "type": config.PMTILES_MIME,
                            "roles": ["visual"]}}))
    stac.refresh_catalog()

    md = store[f"{config.STAC_PREFIX}/ugs-serving-topics/hazards/README.md"].decode()
    assert md.startswith("# ")
    assert config.DATA_LICENSE in md
    assert "Utah Geological Survey" in md
    # Derived from the assets the items actually carry, so the advice cannot describe a format
    # this collection does not publish.
    assert "PMTiles" in md and "GeoParquet" not in md


def test_refresh_catalog_writes_the_feature_service_layer_list(monkeypatch):
    """The Features service reads one layer list from the refresh: each served item's GeoParquet as a
    gs:// path. A pub item outside the served collections is left out."""
    from ugs_warehouse.core import feature_service
    from ugs_warehouse.vector import sink_stac as vec_sink

    store = _mem_gcs(monkeypatch)
    monkeypatch.setattr(stac.config, "EXTERNAL_CATALOGS", [])
    parquet = {"data": {"href": config.public_url(config.archive_path("hazards_qfaults")),
                        "type": config.PARQUET_MIME, "roles": ["data"]}}
    stac.write_item(stac.build_item(
        item_id="hazards_qfaults", collection="hazards", collection_path=vec_sink.collection_path("hazards"),
        geometry=stac.bbox_polygon([0, 1, 2, 3]), bbox=[0, 1, 2, 3], datetime_iso="2026-01-01T00:00:00Z",
        properties={"title": "Quaternary faults", "keywords": ["faults"]}, assets=parquet))
    stac.write_item(stac.build_item(
        item_id="M-1", collection="M", collection_path="ugs-publications/M",
        geometry=stac.bbox_polygon([0, 1, 2, 3]), bbox=[0, 1, 2, 3], datetime_iso="2026-01-01T00:00:00Z",
        properties={}, assets=parquet))

    stac.refresh_catalog()

    layers = json.loads(store[feature_service.OBJECT])["collections"]
    assert layers == [{
        "id": "hazards_qfaults", "title": "Quaternary faults", "description": "Quaternary faults",
        "keywords": ["faults"], "bbox": [0, 1, 2, 3],
        "source": f"gs://{config.BUCKET}/{config.archive_path('hazards_qfaults')}",
        "id_field": "feature_id"}]


def test_feature_service_skips_an_item_without_our_geoparquet():
    from ugs_warehouse.core import feature_service

    elsewhere = {"data": {"href": "https://example.com/x.parquet", "type": config.PARQUET_MIME}}
    assert feature_service.collection({"id": "a", "assets": elsewhere}) is None
    assert feature_service.collection({"id": "b", "assets": {}}) is None


# --- proj and table extensions follow what the properties carry ----------------------------------

def _item(properties):
    return stac.build_item(item_id="x", collection="c", geometry=None, bbox=None,
                           datetime_iso="2026-01-01T00:00:00Z", properties=properties, assets={})


def _collection(fields):
    return stac.build_collection(collection_id="c", collection_path="g/S/c", title="C", description="d",
                                 extent={}, assets={}, item_titles={}, fields=fields)


def test_an_item_declares_the_projection_extension_from_its_proj_properties():
    assert stac.PROJ_EXT in _item({"proj:code": "EPSG:26912"})["stac_extensions"]
    assert stac.PROJ_EXT in _item({"proj:wkt2": "PROJCRS[]"})["stac_extensions"]
    assert "stac_extensions" not in _item({"title": "t"})


def test_an_item_declares_the_table_extension_from_its_table_properties():
    assert stac.TABLE_EXT in _item({"table:row_count": 3})["stac_extensions"]


def test_an_item_declares_proj_and_table_from_what_its_assets_carry():
    item = stac.build_item(item_id="x", collection="c", geometry=None, bbox=None,
                           datetime_iso="2026-01-01T00:00:00Z", properties={},
                           assets={"cog": {"href": "h", "proj:code": "EPSG:26912"},
                                   "data": {"href": "d", "table:columns": [{"name": "a"}]}})
    assert stac.PROJ_EXT in item["stac_extensions"] and stac.TABLE_EXT in item["stac_extensions"]


def test_a_caller_declared_extension_is_not_repeated():
    item = stac.build_item(item_id="x", collection="c", geometry=None, bbox=None,
                           datetime_iso="2026-01-01T00:00:00Z", properties={"proj:code": "EPSG:4326"},
                           assets={}, stac_extensions=[stac.PROJ_EXT], proj_epsg=4326)
    assert item["stac_extensions"] == [stac.PROJ_EXT]


def test_a_collection_declares_proj_and_table_extensions_from_its_fields():
    exts = _collection({"proj:code": "EPSG:26912", "table:row_count": 3})["stac_extensions"]
    assert stac.PROJ_EXT in exts and stac.TABLE_EXT in exts
    exts = _collection({"title": "t"})["stac_extensions"]
    assert stac.PROJ_EXT not in exts and stac.TABLE_EXT not in exts


def test_dedupe_of_feed_rows_does_not_compare_every_pair():
    from ugs_warehouse.pubs.ingest import _split_shared_collection_paths

    compared = []

    class Row(dict):
        def __eq__(self, other):
            compared.append(1)
            return dict.__eq__(self, other)

        __hash__ = None

    rows = [Row(series_id=f"OFR-{i}") for i in range(200)]
    kept, errors = _split_shared_collection_paths(rows)
    assert len(kept) == 200 and errors == [] and len(compared) < 200


def test_build_publication_requires_registered_dois():
    from ugs_warehouse.pubs import sink_stac

    with pytest.raises(TypeError, match="registered_dois"):
        sink_stac.build_publication({"series_id": "OFR-1"}, [])


@pytest.mark.parametrize("stac, expected", [("warehouse/stac", "warehouse/featureserv"),
                                             ("warehouse-sandbox/stac", "warehouse-sandbox/featureserv"),
                                             ("sandbox-stac", "featureserv"),
                                             ("warehouse/stac/", "warehouse/featureserv")])
def test_a_sandbox_refresh_keeps_its_own_layer_list(stac, expected):
    import os
    import subprocess
    import sys

    code = "from ugs_warehouse.core import config; print(config.FEATURES_PREFIX)"
    env = {k: v for k, v in os.environ.items() if k != "WAREHOUSE_FEATURES_PREFIX"}
    env["WAREHOUSE_STAC_PREFIX"] = stac
    env["PYTHONPATH"] = os.pathsep.join(sys.path)  # finds the package without an install
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == expected, out.stderr


def test_feature_service_serves_the_data_asset_not_the_overview():
    from ugs_warehouse.core import feature_service

    asset = lambda path: {"href": config.public_url(path), "type": config.PARQUET_MIME}  # noqa: E731
    assets = {"overview_1": asset(config.overview_path("x", 1)), "data": asset(config.archive_path("x"))}
    served = feature_service.collection({"id": "x", "assets": assets})
    assert served["source"] == f"gs://{config.BUCKET}/{config.archive_path('x')}"


def test_pub_carries_its_scale_as_a_number(capsys):
    coll, _ = _build({"series_id": "GQ-968", "series": "GQ", "pub_scale": "1:24,000"})
    assert coll["ugs:scale_denominator"] == 24000
    entry = stac._collection_index_entry(coll, prefix="GQ-968/")
    assert entry["properties"]["ugs:scale_denominator"] == 24000
    # A scale that is there but unreadable keeps its text, gets no number, and says so.
    odd, _ = _build({"series_id": "M-1", "series": "M", "pub_scale": "0.180555556"})
    assert odd["ugs:scale"] == "0.180555556"
    assert "ugs:scale_denominator" not in odd
    assert "M-1: scale '0.180555556' is not a readable 1:N scale" in capsys.readouterr().err
    assert "ugs:scale_denominator" not in _build({"series_id": "M-2", "series": "M"})[0]
