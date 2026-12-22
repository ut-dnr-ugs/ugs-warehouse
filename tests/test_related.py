"""Relationships → STAC related links + Frictionless foreignKeys + Table ext (hermetic; no DB/GCS).

These cover the pure projection helpers and the sink_stac wiring. The registry round-trip
(resolve()) is exercised by faking `_pg` so no Postgres/GCS is touched.
"""
from ugs_warehouse.core import config
from ugs_warehouse.vector import related, sink_stac
from ugs_warehouse.vector.topics import Topic


def test_both_producers_build_links_and_foreign_keys_through_core_stac(monkeypatch):
    """Serving topics and publications share `stac.related_link` / `stac.foreign_key`, so the
    shapes cannot drift: each producer's output is exactly what the shared builder returned."""
    from ugs_warehouse.core import stac
    from ugs_warehouse.pubs import sink_stac as pubs_sink

    monkeypatch.setattr(stac, "prior_collection_field", lambda *a, **k: None)
    monkeypatch.setattr(stac, "prior_property", lambda *a, **k: None)
    built: dict[str, list] = {"related_link": [], "foreign_key": []}
    for name in built:
        real = getattr(stac, name)

        def spy(*a, _real=real, _name=name, **k):
            out = _real(*a, **k)
            built[_name].append(out)
            return out

        monkeypatch.setattr(stac, name, spy)

    fk = related._foreign_key({"sourceColumn": "a", "targetDomainTopic": "t", "targetColumn": "b"})
    link = related._related_link("t", "hazards")
    assert built == {"related_link": [link], "foreign_key": [fk]}

    built["related_link"].clear()
    built["foreign_key"].clear()
    _, items = pubs_sink.build_publication(
        {"series_id": "OFR-1", "pub_year": "2020", "pub_name": "A map"}, [], override={},
        vector_layers=["geo__Polys"], layers={"geo__Polys": {"rows": 2}, "geo__DMU": {"rows": 2}},
        companion_tables=[{"label": "geo__DMU", "columns": None}],
        relationships=[{"origin": "geo__Polys", "origin_cols": ["MapUnit"], "destination": "geo__DMU",
                        "destination_cols": ["MapUnit"], "detected_by": "inferred", "confidence": 100}], registered_dois=frozenset())
    by_id = {it["id"]: it for it in items}
    polys, dmu = by_id["OFR-1__geo__Polys"], by_id["OFR-1__geo__DMU"]
    assert polys["assets"]["data"]["ugs:foreign_keys"][0] is built["foreign_key"][0]
    assert polys["assets"]["geo__DMU"]["ugs:foreign_keys"][0] is built["foreign_key"][1]
    assert [lk for lk in dmu["links"] if lk["rel"] == "related"][0] is built["related_link"][0]


class _FakeCon:
    def execute(self, *a, **k):
        raise AssertionError("resolve() must not run real SQL in tests")

    def close(self):
        pass


def test_foreign_key_single_and_composite():
    single = related._foreign_key(
        {"sourceColumn": "uwi", "targetDomainTopic": "enmin_ucrc_wells", "targetColumn": "uwi"})
    assert single == {"fields": ["uwi"],
                      "reference": {"resource": "enmin_ucrc_wells",
                                    "href": config.public_url(config.archive_path("enmin_ucrc_wells")),
                                    "fields": ["uwi"]}}

    comp = related._foreign_key(
        {"sourceColumns": ["quad", "year"], "targetDomainTopic": "mapping_quads_24k",
         "targetColumns": ["quad_id", "yr"]})
    assert comp == {"fields": ["quad", "year"],
                    "reference": {"resource": "mapping_quads_24k",
                                  "href": config.public_url(config.archive_path("mapping_quads_24k")),
                                  "fields": ["quad_id", "yr"]}}

    assert related._foreign_key({"targetDomainTopic": "x"}) is None  # no columns → no FK


def test_has_geometry_and_table_columns():
    spatial = {"id": {"type": "INTEGER"}, "geom": {"type": "geometry(MultiPolygon,4326)"}}
    aspatial = {"uwi": {"type": "TEXT"}, "depth": {"type": "DOUBLE", "description": "ft"}}
    assert related._has_geometry(spatial) is True
    assert related._has_geometry(aspatial) is False

    cols = related._table_columns(aspatial)
    assert {"name": "uwi", "type": "TEXT"} in cols
    assert {"name": "depth", "type": "DOUBLE", "description": "ft"} in cols


def test_resolve_emits_links_fks_and_aspatial_assets(monkeypatch):
    # Parent "enmin_ucrc_wells": one OUTGOING FK (→ mapping_quads_24k), one aspatial child
    # (enmin_ucrc_boxes, no geometry → materialised), one spatial child (link only).
    monkeypatch.setattr(related.source, "_connect", lambda: _FakeCon())
    monkeypatch.setattr(related, "_materialize_child",
                        lambda con, child, schema, disp, rel, bs, parent, **k: {
                            "href": "h", "type": related.PARQUET_MIME,
                            "roles": ["data", "related"], "title": disp,
                            "ugs:foreign_keys": [related._foreign_key(rel)]})

    def fake_pg(con, sql):
        if "domain_topic =" in sql:  # outgoing FKs of the parent
            return [('[{"sourceColumn": "quad", "targetDomainTopic": "mapping_quads_24k", '
                     '"targetColumn": "quad_id"}]',)]
        if "domain_topic IN" in sql:  # FK targets' schema + display + business_schema
            return [("mapping_quads_24k", "mapping", "24k Quads",
                     '{"quad_id": {"type": "TEXT"}, "geom": {"type": "geometry(Polygon,4326)"}}')]
        # incoming children (containment query): one aspatial, one spatial
        return [
            ("enmin_ucrc_boxes", "energy_mineral", "UCRC core boxes",
             '{"uwi": {"type": "TEXT"}}',
             '[{"sourceColumn": "uwi", "targetDomainTopic": "enmin_ucrc_wells", '
             '"targetColumn": "uwi"}]', "uwi"),
            ("enmin_ucrc_sites", "energy_mineral", "UCRC sites",
             '{"geom": {"type": "geometry(Point,4326)"}}',
             '[{"sourceColumn": "uwi", "targetDomainTopic": "enmin_ucrc_wells", '
             '"targetColumn": "uwi"}]', "objectid"),
        ]
    monkeypatch.setattr(related, "_pg", fake_pg)

    out = related.resolve(Topic(schema="energy_mineral", layer="enmin_ucrc_wells_current"))

    # Outgoing FK → foreignKeys on the parent + a related link to the target.
    # reference.href resolves the join: `resource` alone is a bare topic name.
    assert {"fields": ["quad"],
            "reference": {"resource": "mapping_quads_24k",
                          "href": config.public_url(config.archive_path("mapping_quads_24k")),
                          "fields": ["quad_id"]}} in out["foreign_keys"]
    hrefs = [lk["href"] for lk in out["links"]]
    assert any("mapping_quads_24k" in h for h in hrefs)        # outgoing target link
    assert any("enmin_ucrc_sites" in h for h in hrefs)         # spatial child link
    assert all(lk["rel"] == "related" for lk in out["links"])
    # Aspatial child materialised as an asset; spatial child is NOT an asset (it has its own item).
    assert "enmin_ucrc_boxes" in out["assets"]
    assert "enmin_ucrc_sites" not in out["assets"]
    assert out["assets"]["enmin_ucrc_boxes"]["roles"] == ["data", "related"]


def test_resolve_materialises_an_aspatial_outgoing_target(monkeypatch):
    # An OUTGOING FK to an aspatial lookup (wetlands_plants_site → wetlands_plants_projects). The
    # target has no STAC item of its own, so it must be materialised as a related-table asset (like an
    # aspatial child), NOT emitted as a dangling geo+json link (warehouse#347). Its FK is flipped to
    # the asset's own orientation (target.projectcode → parent.project) for the viewer's click-join.
    monkeypatch.setattr(related.source, "_connect", lambda: _FakeCon())
    monkeypatch.setattr(related, "_materialize_child",
                        lambda con, topic, schema, disp, rel, bs, parent, **k: {
                            "href": "h", "type": related.PARQUET_MIME,
                            "roles": ["data", "related"], "title": disp,
                            "ugs:foreign_keys": [related._foreign_key(rel)]})

    def fake_pg(con, sql):
        if "domain_topic =" in sql:  # outgoing FKs of the parent
            return [('[{"sourceColumn": "project", "targetDomainTopic": "wetlands_plants_projects", '
                     '"targetColumn": "projectcode"}]',)]
        if "domain_topic IN" in sql:  # target meta: schema, display, aspatial business_schema
            return [("wetlands_plants_projects", "wetlands", "Wetlands Plants Projects",
                     '{"projectcode": {"type": "TEXT"}}')]
        return []  # no incoming children
    monkeypatch.setattr(related, "_pg", fake_pg)

    out = related.resolve(Topic(schema="wetlands", layer="wetlands_plants_site_current"))

    # Materialised as a related asset; NOT a link (the item does not exist → the link would dangle).
    assert "wetlands_plants_projects" in out["assets"]
    assert out["assets"]["wetlands_plants_projects"]["roles"] == ["data", "related"]
    assert not any("wetlands_plants_projects" in lk["href"] for lk in out["links"])
    # The FK on the parent's own data asset stays in the declared (parent → target) orientation.
    assert {"fields": ["project"],
            "reference": {"resource": "wetlands_plants_projects",
                          "href": config.public_url(config.archive_path("wetlands_plants_projects")),
                          "fields": ["projectcode"]}} in out["foreign_keys"]
    # The materialised asset's own FK is flipped to (target → parent) so the click-join filters
    # the lookup by the clicked parent row.
    assert out["assets"]["wetlands_plants_projects"]["ugs:foreign_keys"] == [{
        "fields": ["projectcode"],
        "reference": {"resource": "wetlands_plants_site",
                      "href": config.public_url(config.archive_path("wetlands_plants_site")),
                      "fields": ["project"]}}]


def test_resolve_links_an_outgoing_target_with_no_business_schema(monkeypatch):
    # A spatial outgoing target can have a target_schema but no business_schema row in the registry.
    # It must still LINK to its item, never be materialised: materialising on an unconfirmed schema
    # would COPY a possibly-spatial table and drop the valid link. Only a CONFIRMED geometry-less
    # target is materialised.
    monkeypatch.setattr(related.source, "_connect", lambda: _FakeCon())

    def _no_materialise(*a, **k):
        raise AssertionError("must not materialise a target whose geometry is unconfirmed")
    monkeypatch.setattr(related, "_materialize_child", _no_materialise)

    def fake_pg(con, sql):
        if "domain_topic =" in sql:
            return [('[{"sourceColumn": "quad", "targetDomainTopic": "mapping_quads_24k", '
                     '"targetColumn": "quad_id"}]',)]
        if "domain_topic IN" in sql:  # has a target_schema but NULL business_schema
            return [("mapping_quads_24k", "mapping", "24k Quads", None)]
        return []
    monkeypatch.setattr(related, "_pg", fake_pg)

    out = related.resolve(Topic(schema="hazards", layer="hazards_qfaults_current"))
    assert any("mapping_quads_24k" in lk["href"] for lk in out["links"])
    assert out["assets"] == {}


def test_resolve_materialises_a_repeated_outgoing_target_once(monkeypatch):
    # Two outgoing FKs to the SAME aspatial lookup: materialise it once and keep BOTH flipped FKs on
    # the single asset. A re-COPY would repeat the DB read + GCS upload, and an overwrite would drop
    # every FK but the last.
    monkeypatch.setattr(related.source, "_connect", lambda: _FakeCon())
    calls = {"n": 0}

    def fake_materialise(con, topic, schema, disp, rel, bs, parent, **k):
        calls["n"] += 1
        return {"href": "h", "type": related.PARQUET_MIME, "roles": ["data", "related"],
                "title": disp, "ugs:foreign_keys": [related._foreign_key(rel)]}
    monkeypatch.setattr(related, "_materialize_child", fake_materialise)

    def fake_pg(con, sql):
        if "domain_topic =" in sql:  # two outgoing FKs, same target, different columns
            return [('[{"sourceColumn": "project", "targetDomainTopic": "wetlands_plants_projects", '
                     '"targetColumn": "projectcode"}, '
                     '{"sourceColumn": "altproject", "targetDomainTopic": "wetlands_plants_projects", '
                     '"targetColumn": "altcode"}]',)]
        if "domain_topic IN" in sql:
            return [("wetlands_plants_projects", "wetlands", "Wetlands Projects Dataset",
                     '{"projectcode": {"type": "TEXT"}}')]
        return []
    monkeypatch.setattr(related, "_pg", fake_pg)

    out = related.resolve(Topic(schema="wetlands", layer="wetlands_plants_site_current"))
    assert calls["n"] == 1  # materialised once, not once per relationship
    fks = out["assets"]["wetlands_plants_projects"]["ugs:foreign_keys"]
    assert len(fks) == 2
    assert [f["fields"] for f in fks] == [["projectcode"], ["altcode"]]
    assert all(f["reference"]["resource"] == "wetlands_plants_site" for f in fks)


def test_resolve_graceful_on_db_error(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no grant on raw.schema_registry")
    monkeypatch.setattr(related.source, "_connect", lambda: _FakeCon())
    monkeypatch.setattr(related, "_pg", boom)
    out = related.resolve(Topic(schema="hazards", layer="hazards_qfaults_current"))
    assert out == {"assets": {}, "links": [], "foreign_keys": []}


def test_sink_stac_links_the_topics_features_collection(monkeypatch):
    """featureserv names its collections after the STAC item id, so the queryable endpoint is
    addressable on the item and nowhere else — the collection doc can only link the service root."""
    captured: dict = {}
    monkeypatch.setattr(sink_stac, "_bbox", lambda c, v: [0, 1, 2, 3])
    monkeypatch.setattr(sink_stac, "_row_count", lambda c, v: 5)
    monkeypatch.setattr(sink_stac, "_table_columns", lambda c, v: [])
    # Both read GCS for a real object; unpatched they retry against a bucket this test has no
    # business touching, which is minutes of backoff, not a failure.
    monkeypatch.setattr(sink_stac.stac, "manual_override", lambda iid: {})
    monkeypatch.setattr(sink_stac.stac, "prior_property", lambda cp, iid, prop: None)
    monkeypatch.setattr(sink_stac.stac, "prior_file_fields", lambda cp, iid: {})
    monkeypatch.setattr(sink_stac.gcs, "exists", lambda p: False)
    monkeypatch.setattr(sink_stac.stac, "build_item",
                        lambda **k: captured.update(k) or {"assets": k["assets"]})
    monkeypatch.setattr(sink_stac.stac, "attach_renders", lambda i: None)
    monkeypatch.setattr(sink_stac.stac, "attach_classification", lambda i: None)
    monkeypatch.setattr(sink_stac.stac, "write_item", lambda i: "stac/path.json")

    sink_stac.write(Topic(schema="hazards", layer="hazards_qfaults_current"), None, "v")

    svc = [lk for lk in captured["extra_links"] if lk["rel"] == "service"]
    assert len(svc) == 1
    assert svc[0]["href"] == f"{sink_stac.config.PGF_BASE_URL}/collections/hazards_qfaults"


def test_sink_stac_wires_related(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(sink_stac, "_bbox", lambda c, v: [0, 1, 2, 3])
    monkeypatch.setattr(sink_stac, "_row_count", lambda c, v: 5)
    monkeypatch.setattr(sink_stac, "_table_columns", lambda c, v: [{"name": "uwi", "type": "string"}])
    # Keep the write path off GCS — unpatched, these read real objects and burn minutes
    # in retry backoff before falling back to their defaults.
    monkeypatch.setattr(sink_stac.stac, "manual_override", lambda iid: {})
    monkeypatch.setattr(sink_stac.stac, "prior_property", lambda cp, iid, prop: None)
    monkeypatch.setattr(sink_stac.stac, "prior_file_fields", lambda cp, iid: {})
    monkeypatch.setattr(sink_stac.gcs, "exists", lambda p: False)
    real_build = sink_stac.stac.build_item

    def build(**k):
        captured.update(k)
        captured["item"] = real_build(**k)
        return captured["item"]

    monkeypatch.setattr(sink_stac.stac, "build_item", build)
    monkeypatch.setattr(sink_stac.stac, "attach_renders", lambda i: None)
    monkeypatch.setattr(sink_stac.stac, "attach_classification", lambda i: None)
    monkeypatch.setattr(sink_stac.stac, "stamp_file_meta", lambda i: None)
    monkeypatch.setattr(sink_stac.stac, "write_item", lambda i: "stac/path.json")

    related_info = {
        "assets": {"boxes": {"href": "h", "type": "application/vnd.apache.parquet",
                             "roles": ["data", "related"], "title": "UCRC core boxes",
                             "table:columns": [{"name": "uwi"}]}},
        "links": [{"rel": "related", "href": "u", "type": "application/geo+json", "title": "quads"}],
        "foreign_keys": [{"fields": ["quad"],
                          "reference": {"resource": "mapping_quads_24k",
                                        "href": "https://cdn.example/quads.parquet",
                                        "fields": ["quad_id"]}}],
    }
    sink_stac.write(Topic(schema="energy_mineral", layer="enmin_ucrc_wells_current"),
                    None, "v", related=related_info)

    assets = captured["assets"]
    assert {"data", "pmtiles", "boxes"} <= set(assets)
    assert "ducklake" not in assets  # public catalog: DuckLake locator withheld (unreadable to public)
    assert assets["data"]["ugs:foreign_keys"] == related_info["foreign_keys"]  # FK on the data asset
    assert "related" in assets["boxes"]["roles"]
    # related link appended to the item's links; Table ext declared (boxes has table:columns).
    assert any(lk.get("rel") == "related" for lk in captured["extra_links"])
    assert sink_stac.stac.TABLE_EXT in captured["item"]["stac_extensions"]


def test_sink_stac_ducklake_review_only(monkeypatch):
    """The DuckLake locator is stamped only for the review catalog, never the public one."""
    captured: dict = {}
    monkeypatch.setattr(sink_stac, "_bbox", lambda c, v: [0, 1, 2, 3])
    monkeypatch.setattr(sink_stac, "_row_count", lambda c, v: 5)
    monkeypatch.setattr(sink_stac, "_table_columns", lambda c, v: [{"name": "uwi", "type": "string"}])
    # Keep the write path off GCS — unpatched, these read real objects and burn minutes
    # in retry backoff before falling back to their defaults.
    monkeypatch.setattr(sink_stac.stac, "manual_override", lambda iid: {})
    monkeypatch.setattr(sink_stac.stac, "prior_property", lambda cp, iid, prop: None)
    monkeypatch.setattr(sink_stac.stac, "prior_file_fields", lambda cp, iid: {})
    monkeypatch.setattr(sink_stac.gcs, "exists", lambda p: False)
    monkeypatch.setattr(sink_stac.stac, "build_item",
                        lambda **k: captured.update(k) or {"assets": k["assets"]})
    monkeypatch.setattr(sink_stac.stac, "attach_renders", lambda i: None)
    monkeypatch.setattr(sink_stac.stac, "attach_classification", lambda i: None)
    monkeypatch.setattr(sink_stac.stac, "write_item", lambda i: "stac/path.json")
    monkeypatch.setattr(sink_stac.config, "IS_REVIEW_CATALOG", True)

    sink_stac.write(Topic(schema="energy_mineral", layer="enmin_ucrc_wells_current"), None, "v")

    dl = captured["assets"]["ducklake"]
    assert dl["type"] == "application/x-ducklake-table"
    assert dl["href"].startswith("gs://") and dl["href"].endswith("energy_mineral/enmin_ucrc_wells")


def test_sort_columns_fk_then_first_time_column():
    rel = {"sourceColumn": "monitoring_locationid", "targetDomainTopic": "gw_monitoring_locations",
           "targetColumn": "monitoring_locationid"}
    types = {"measuredlevel": "NUMERIC", "readingdate": "TIMESTAMP",
             "monitoring_locationid": "VARCHAR", "loaddate": "DATE"}
    assert related._sort_columns(rel, types) == ["monitoring_locationid", "readingdate"]
    assert related._sort_columns(rel, {"monitoring_locationid": "VARCHAR", "x": "TEXT"}) == ["monitoring_locationid"]
    assert related._sort_columns(rel, {"x": "TEXT"}) == []


def test_is_text_matches_varchar_and_text():
    assert related._is_text("VARCHAR")
    assert related._is_text("VARCHAR(64)")
    assert related._is_text("TEXT")
    assert not related._is_text("INTEGER")
    assert not related._is_text("TIMESTAMP")


def test_child_select_quotes_and_orders():
    sql = related._child_select("gw", "gw_reading_current", ["monitoring_locationid", 'odd"col'],
                                frozenset({"monitoring_locationid"}))
    assert sql == ('SELECT * FROM "gw"."gw_reading_current" '
                   'ORDER BY "monitoring_locationid" COLLATE "C", "odd""col"')
    assert related._child_select("s", "t", [], limit=5) == 'SELECT * FROM "s"."t" LIMIT 5'


class _WidthCon:
    def __init__(self, width):
        self.width = width

    def execute(self, sql, params=None):
        self.sql, self.params = sql, params
        return self

    def fetchone(self):
        return (self.width,)


def test_rows_per_group_targets_archive_bytes():
    from ugs_warehouse.vector import sink_archive
    con = _WidthCon(256)
    assert related._rows_per_group(con, "gw", "gw_reading_current") == \
        sink_archive.TARGET_ROW_GROUP_BYTES // 256
    assert "postgres_query" in con.sql and con.params[1].endswith(f"LIMIT {related._SAMPLE_ROWS}")
    assert related._rows_per_group(_WidthCon(None), "s", "t") == sink_archive.ROW_GROUP_MAX
    assert related._rows_per_group(_WidthCon(10**9), "s", "t") == sink_archive.ROW_GROUP_MIN


_GW_REL = {"sourceColumn": "monitoring_locationid", "targetDomainTopic": "gw_wells",
           "targetColumn": "monitoring_locationid"}
_GW_TYPES = {"monitoring_locationid": "VARCHAR", "readingdate": "TIMESTAMP", "objectid": "INTEGER",
             "measureddtw": "DECIMAL(38,8)", "temperature": "DOUBLE",
             "typeid": "NUMERIC(38,8)", "note": "VARCHAR"}


def test_summary_select_means_measures_per_parent_day():
    sql = related._summary_select("gw", "gw_reading_current", ["monitoring_locationid"], "readingdate",
                                  ["measureddtw"], frozenset({"monitoring_locationid"}))
    assert sql == (
        'SELECT "monitoring_locationid", date_trunc(\'day\', "readingdate")::date AS "readingdate", '
        'avg("measureddtw")::double precision AS "measureddtw", count(*)::int AS n_records '
        'FROM "gw"."gw_reading_current" WHERE "readingdate" IS NOT NULL '
        'GROUP BY "monitoring_locationid", date_trunc(\'day\', "readingdate")::date '
        'ORDER BY "monitoring_locationid" COLLATE "C", date_trunc(\'day\', "readingdate")::date')


def test_daily_summaries_explicit_opt_in_registry():
    assert set(related.DAILY_SUMMARIES) >= {"gw_reading", "gw_flow"}
    assert related.DAILY_SUMMARIES["gw_reading"].time_column == "readingdate"
    assert related.DAILY_SUMMARIES["gw_flow"].time_column == "flowdate"
    assert related.DAILY_SUMMARIES["gw_flow"].measures == ("discharge",)


class _SummaryCon:
    """Records COPY/SELECT statements and answers count/sum and width queries."""
    def __init__(self, days, records, width=256, touch_files=False):
        self.sql, self.days, self.records, self.width = [], days, records, width
        self.touch_files = touch_files
        self._last = None

    def execute(self, sql, *a):
        self.sql.append(sql)
        if self.touch_files and sql.startswith("COPY "):
            target = sql.split(" TO '", 1)[1].split("'", 1)[0]
            with open(target, "wb") as fp:
                fp.write(b"parquet")
        if "avg(len(to_json" in sql:
            self._last = (self.width,)
        elif "coalesce(sum(" in sql:
            self._last = (self.days, self.records)
        else:
            self._last = None
        return self

    def fetchone(self):
        return self._last


def _summary(monkeypatch, types, con, *, child_topic="gw_reading", rel=_GW_REL):
    monkeypatch.setattr(related, "_layout", lambda c, s, t, r, **k: (
        types, related._sort_columns(r, types),
        frozenset(c for c in related._sort_columns(r, types) if related._is_text(types[c]))))
    uploads = []
    monkeypatch.setattr(related.gcs, "upload", lambda local, path, **k: uploads.append((local, path)) or {})
    monkeypatch.setattr(related.stac, "file_fields", lambda meta: {})
    asset = related._materialize_summary(con, child_topic, "gw", "Readings", rel, "gw_wells")
    return asset, uploads


def test_materialize_summary_writes_daily_means(monkeypatch):
    con = _SummaryCon(days=100, records=2400)
    asset, uploads = _summary(monkeypatch, _GW_TYPES, con)
    assert [p for _, p in uploads] == [f"{config.ARCHIVE_PREFIX}/gw_wells/related/gw_reading_daily.parquet"]
    copies = [s for s in con.sql if s.startswith("COPY")]
    # Fits in one row group (100 <= rows): uploads first directly with no rewrite.
    assert len(copies) == 1
    assert uploads[0][0].endswith(".first.parquet")
    copy = copies[0]
    # Only declared measures are averaged; unconfigured NUMERIC IDs, integers, and text are excluded.
    assert 'avg("measureddtw")' in copy and 'avg("temperature")' in copy
    assert "typeid" not in copy and "objectid" not in copy and "note" not in copy
    assert asset["roles"] == ["data", "related"]
    assert asset["table:row_count"] == 100
    assert asset["ugs:summary"] == {"of": "gw_reading", "period": "P1D", "method": "mean",
                                    "count_column": "n_records"}
    assert asset["ugs:foreign_keys"][0]["fields"] == ["monitoring_locationid"]
    assert [(c["name"], c["type"]) for c in asset["table:columns"]] == [
        ("monitoring_locationid", "string"),
        ("readingdate", "date"),
        ("temperature", "number"),
        ("measureddtw", "number"),
        ("n_records", "integer"),
    ]


def test_materialize_summary_skips_unconfigured_children(monkeypatch):
    con = _SummaryCon(days=100, records=2400)
    asset, uploads = _summary(monkeypatch, _GW_TYPES, con, child_topic="gw_notes")
    assert asset is None and uploads == [] and con.sql == []


def test_materialize_summary_skips_stale_composite_fk(monkeypatch):
    rel = {"sourceColumns": ["monitoring_locationid", "missing_col"],
           "targetDomainTopic": "gw_wells",
           "targetColumns": ["monitoring_locationid", "missing_col"]}
    con = _SummaryCon(days=100, records=2400)
    asset, uploads = _summary(monkeypatch, _GW_TYPES, con, rel=rel)
    assert asset is None and uploads == [] and con.sql == []


def test_materialize_summary_handles_lowercase_timestamp_type(monkeypatch):
    lower_types = {**_GW_TYPES, "readingdate": "timestamp without time zone"}
    asset, _ = _summary(monkeypatch, lower_types, _SummaryCon(days=100, records=2400))
    assert asset is not None
    assert asset["table:row_count"] == 100


def test_materialize_summary_rewrites_and_unlinks_when_multi_row_group(monkeypatch):
    import os
    con = _SummaryCon(days=500_000, records=2_000_000, width=256, touch_files=True)
    seen_first_exists = []

    def fake_upload(local, path, **k):
        first = local.replace(".parquet", ".first.parquet")
        seen_first_exists.append(os.path.exists(first))
        return {}

    monkeypatch.setattr(related, "_layout", lambda c, s, t, r, **k: (
        _GW_TYPES, related._sort_columns(r, _GW_TYPES),
        frozenset(c for c in related._sort_columns(r, _GW_TYPES) if related._is_text(_GW_TYPES[c]))))
    monkeypatch.setattr(related.gcs, "upload", fake_upload)
    monkeypatch.setattr(related.stac, "file_fields", lambda meta: {})

    asset = related._materialize_summary(con, "gw_reading", "gw", "Readings", _GW_REL, "gw_wells")
    copies = [s for s in con.sql if s.startswith("COPY")]
    assert len(copies) == 2
    assert seen_first_exists == [False]
    assert asset["table:row_count"] == 500_000


def test_materialize_summary_skips_when_it_would_not_shrink(monkeypatch):
    con = _SummaryCon(days=100, records=150)
    asset, uploads = _summary(monkeypatch, _GW_TYPES, con)
    assert asset is None and uploads == []
    # Ratio check runs on `first`, skipping the rewrite COPY completely.
    assert len([s for s in con.sql if s.startswith("COPY")]) == 1


def test_materialize_summary_skips_daily_or_unmeasured_children(monkeypatch):
    dated = {**_GW_TYPES, "readingdate": "DATE"}
    assert _summary(monkeypatch, dated, _SummaryCon(1, 99))[0] is None
    no_measures = {"monitoring_locationid": "VARCHAR", "readingdate": "TIMESTAMP", "objectid": "INTEGER"}
    assert _summary(monkeypatch, no_measures, _SummaryCon(1, 99))[0] is None
    no_time = {"monitoring_locationid": "VARCHAR", "measureddtw": "DOUBLE"}
    assert _summary(monkeypatch, no_time, _SummaryCon(1, 99))[0] is None


def test_resolve_adds_the_summary_next_to_its_child(monkeypatch):
    monkeypatch.setattr(related.source, "_connect", lambda: _FakeCon())
    monkeypatch.setattr(related, "_materialize_child", lambda *a, **k: {"href": "raw"})
    monkeypatch.setattr(related, "_materialize_summary", lambda *a, **k: {"href": "daily"})

    def fake_pg(con, sql):
        if "domain_topic =" in sql:
            return [("[]",)]
        return [("gw_reading", "gw", "Readings", '{"readingdate": {"type": "TIMESTAMP"}}',
                 '[{"sourceColumn": "monitoring_locationid", "targetDomainTopic": "gw_wells", '
                 '"targetColumn": "monitoring_locationid"}]', "readingid")]
    monkeypatch.setattr(related, "_pg", fake_pg)

    out = related.resolve(Topic(schema="gw", layer="gw_wells_current"))
    assert out["assets"] == {"gw_reading": {"href": "raw"}, "gw_reading_daily": {"href": "daily"}}


def test_rows_for_width_clamps_to_archive_limits():
    assert related._rows_for_width(0) == related.sink_archive.ROW_GROUP_MAX
    assert related._rows_for_width(10**9) == related.sink_archive.ROW_GROUP_MIN
    assert related._rows_for_width(200) == related.sink_archive.TARGET_ROW_GROUP_BYTES // 200
