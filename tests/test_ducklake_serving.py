"""Tests for Lane B DuckLake serving: topics, discovery, streaming transform, sink skip, and
related child + daily summary materialization."""
from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

import duckdb
import pytest

from ugs_warehouse.vector import ducklake, ingest, related, source, topics
from ugs_warehouse.vector.topics import Topic, from_pubsub


def _seed_ducklake_db(db_path: Path) -> None:
    """Create a local DuckDB file shaped like an attached DuckLake `warehouse` catalog."""
    con = duckdb.connect(db_path.as_posix())
    con.execute("INSTALL spatial; LOAD spatial; SET TimeZone = 'UTC';")
    con.execute("CREATE SCHEMA ufn")
    con.execute(
        """
        CREATE TABLE ufn.ufn_stations AS
        SELECT 'wellington' AS site_id, 'Wellington' AS name, 4326 AS target_epsg,
               ST_Point(-110.7312, 39.4447) AS geom
        UNION ALL
        SELECT 'ogden-bay' AS site_id, 'Ogden Bay' AS name, 4326 AS target_epsg,
               ST_Point(-112.1761, 41.1789) AS geom
        UNION ALL
        SELECT 'bluff' AS site_id, 'Bluff' AS name, 4326 AS target_epsg,
               NULL::GEOMETRY AS geom
        """
    )
    con.execute(
        """
        CREATE TABLE ufn.ufn_readings (
            site_id VARCHAR,
            logger_id VARCHAR,
            ts_utc TIMESTAMPTZ,
            ts_local TIMESTAMP,
            FC_mass DOUBLE,
            LE DOUBLE,
            FC_QC INTEGER,
            WD DOUBLE
        )
        """
    )
    # 3 readings per day across 2 days for wellington, plus 2 readings on 1 day for each of
    # ogden-bay's two loggers (ratio > 2.0 so daily summary materializes).
    rows = [
        ("wellington", "flux_csformat", dt.datetime(2026, 7, 1, 0, 30, tzinfo=dt.timezone.utc),
         dt.datetime(2026, 6, 30, 17, 30), 1.0, 10.0, 0, 180.0),
        ("wellington", "flux_csformat", dt.datetime(2026, 7, 1, 1, 0, tzinfo=dt.timezone.utc),
         dt.datetime(2026, 6, 30, 18, 0), 3.0, 30.0, 1, 190.0),
        ("wellington", "flux_csformat", dt.datetime(2026, 7, 1, 12, 0, tzinfo=dt.timezone.utc),
         dt.datetime(2026, 7, 1, 5, 0), 5.0, 50.0, 0, 200.0),
        ("wellington", "flux_csformat", dt.datetime(2026, 7, 2, 1, 0, tzinfo=dt.timezone.utc),
         dt.datetime(2026, 7, 1, 18, 0), 2.0, 20.0, 0, 90.0),
        ("wellington", "flux_csformat", dt.datetime(2026, 7, 2, 2, 0, tzinfo=dt.timezone.utc),
         dt.datetime(2026, 7, 1, 19, 0), 4.0, 40.0, 0, 100.0),
        ("ogden-bay", "flux_csformat", dt.datetime(2026, 7, 1, 6, 0, tzinfo=dt.timezone.utc),
         dt.datetime(2026, 6, 30, 23, 0), 10.0, 100.0, 0, 270.0),
        ("ogden-bay", "flux_csformat", dt.datetime(2026, 7, 1, 12, 0, tzinfo=dt.timezone.utc),
         dt.datetime(2026, 7, 1, 5, 0), 20.0, 200.0, 0, 280.0),
        ("ogden-bay", "flux_csformat-2", dt.datetime(2026, 7, 1, 6, 0, tzinfo=dt.timezone.utc),
         dt.datetime(2026, 6, 30, 23, 0), 50.0, 500.0, 0, 270.0),
        ("ogden-bay", "flux_csformat-2", dt.datetime(2026, 7, 1, 12, 0, tzinfo=dt.timezone.utc),
         dt.datetime(2026, 7, 1, 5, 0), 70.0, 700.0, 0, 280.0),
    ]
    con.executemany("INSERT INTO ufn.ufn_readings VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    con.close()


def _attach_local(db_path: Path):
    def _attach(con):
        existing = con.execute(
            "SELECT 1 FROM duckdb_databases() WHERE database_name = ?",
            [ducklake.CATALOG_ALIAS],
        ).fetchone()
        if not existing:
            con.execute(f"ATTACH '{db_path.as_posix()}' AS {ducklake.CATALOG_ALIAS} (READ_ONLY)")
        return ducklake.CATALOG_ALIAS
    return _attach


def test_topic_ducklake_parse_stem_and_pubsub():
    t = Topic.parse("ducklake:ufn.ufn_stations")
    assert t == Topic(schema="ufn", layer="ufn_stations", backend="ducklake")
    assert t.stem == "ufn_stations"
    assert t.fqn == "ufn.ufn_stations"
    assert t.cli_spec == "ducklake:ufn.ufn_stations"
    assert Topic.parse(t.cli_spec) == t

    pg = Topic.parse("hazards.hazards_qfaults_current")
    assert pg.backend == "postgres" and pg.stem == "hazards_qfaults"
    assert pg.cli_spec == "hazards.hazards_qfaults_current"
    assert Topic.parse("postgres:hazards.hazards_qfaults_current") == pg

    ev = from_pubsub({"schema": "ufn", "topic": "ufn_stations", "backend": "ducklake"})
    assert ev == t

    with pytest.raises(ValueError, match="backend"):
        Topic.parse("sqlite:ufn.ufn_stations")
    with pytest.raises(ValueError, match="topic must be"):
        Topic.parse("ducklake:nodot")
    with pytest.raises(ValueError, match="backend"):
        Topic(schema="ufn", layer="ufn_stations", backend="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="backend"):
        from_pubsub({"schema": "ufn", "topic": "ufn_stations", "backend": 123})


def test_pubsub_push_preserves_ducklake_prefix_and_gates_schema(monkeypatch):
    import base64
    import json

    from fastapi.testclient import TestClient

    from service import main as svc

    queued = []
    monkeypatch.setattr(svc, "INGEST_INLINE", False)
    monkeypatch.setattr(svc, "_start_ingest_job", lambda spec: queued.append(spec) or "exec-1")
    monkeypatch.setattr(svc, "DUCKLAKE_SCHEMAS", ("ufn",))

    client = TestClient(svc.app)

    def _envelope(payload: dict) -> dict:
        encoded = base64.b64encode(json.dumps(payload).encode()).decode()
        return {"message": {"data": encoded}}

    r1 = client.post("/", json=_envelope({"schema": "ufn", "topic": "ufn_stations", "backend": "ducklake"}))
    assert r1.status_code == 200
    assert r1.json()["status"] == "queued"
    assert queued == ["ducklake:ufn.ufn_stations"]

    # Schema not in DUCKLAKE_SCHEMAS is skipped cleanly.
    r2 = client.post("/", json=_envelope({"schema": "other", "topic": "x", "backend": "ducklake"}))
    assert r2.status_code == 200
    assert r2.json()["status"] == "skipped"
    assert "DUCKLAKE_SCHEMAS" in r2.json()["reason"]


def test_retire_skips_drop_table_for_ducklake_topics(monkeypatch):
    from ugs_warehouse.vector import retire

    dropped = []
    monkeypatch.setattr(retire.maintain, "drop_table", lambda *a, **k: dropped.append(a))
    monkeypatch.setattr(retire, "references", lambda stem: [])
    monkeypatch.setattr(retire.styles, "entry_for", lambda stem: None)
    monkeypatch.setattr(retire, "artifact_paths", lambda topic: [])
    monkeypatch.setattr(retire.gcs, "exists", lambda p: False)

    rc = retire.retire(Topic(schema="ufn", layer="ufn_stations", backend="ducklake"), dry_run=True)
    assert rc == 0
    assert dropped == []


def test_stream_ducklake_raises_runtime_error_when_dsn_unset(monkeypatch):
    monkeypatch.setattr(ducklake, "CATALOG_DSN", "")
    with pytest.raises(RuntimeError, match="DUCKLAKE_CATALOG_DSN"):
        source.stream_transformed(Topic(schema="ufn", layer="ufn_stations", backend="ducklake"))


def test_discover_prefers_ducklake_on_stem_collision(monkeypatch, capsys):
    class _FakePgCon:
        def execute(self, sql, params=None):
            return self
        def fetchall(self):
            return [("ufn", "ufn_stations_current"), ("hazards", "hazards_qfaults_current")]
        def close(self):
            pass

    monkeypatch.setattr(source, "_connect", lambda: _FakePgCon())
    monkeypatch.setattr(
        source, "_discover_ducklake",
        lambda: [Topic(schema="ufn", layer="ufn_stations", backend="ducklake")],
    )

    out = source.discover()
    assert out == [
        Topic(schema="hazards", layer="hazards_qfaults_current", backend="postgres"),
        Topic(schema="ufn", layer="ufn_stations", backend="ducklake"),
    ]
    assert "preferring DuckLake" in capsys.readouterr().err


def test_ingest_data_sinks_skips_ducklake_for_ducklake_topics():
    dl_topic = Topic(schema="ufn", layer="ufn_stations", backend="ducklake")
    pg_topic = Topic(schema="hazards", layer="hazards_qfaults_current", backend="postgres")

    dl_names = [name for name, _ in ingest._data_sinks(dl_topic, None, "v", {})]
    pg_names = [name for name, _ in ingest._data_sinks(pg_topic, None, "v", {})]
    assert "ducklake" not in dl_names
    assert dl_names == ["archive", "overview", "geojson", "pmtiles"]
    assert pg_names[0] == "ducklake"


def test_stream_transformed_reads_ducklake_with_null_geometries(tmp_path, monkeypatch):
    db_path = tmp_path / "warehouse.duckdb"
    _seed_ducklake_db(db_path)
    monkeypatch.setattr(ducklake, "CATALOG_DSN", "host=localhost dbname=test")
    monkeypatch.setattr(ducklake, "attach", _attach_local(db_path))

    topic = Topic(schema="ufn", layer="ufn_stations", backend="ducklake")
    con, view = source.stream_transformed(topic)
    try:
        rows = con.execute(
            f"SELECT site_id, geom IS NOT NULL, feature_id FROM {view} ORDER BY site_id"
        ).fetchall()
        assert len(rows) == 3
        assert [(r[0], r[1]) for r in rows] == [
            ("bluff", False),
            ("ogden-bay", True),
            ("wellington", True),
        ]
        assert sorted(r[2] for r in rows) == [1, 2, 3]
    finally:
        con.close()


def test_discover_ducklake_finds_spatial_tables_only(tmp_path, monkeypatch):
    db_path = tmp_path / "warehouse.duckdb"
    _seed_ducklake_db(db_path)
    monkeypatch.setattr(ducklake, "CATALOG_DSN", "host=localhost dbname=test")
    monkeypatch.setattr(ducklake, "attach", _attach_local(db_path))
    monkeypatch.setattr(source, "TABLE_SUFFIX", "_current")
    monkeypatch.setattr(source, "DUCKLAKE_SCHEMAS", ("ufn",))

    found = source._discover_ducklake()
    assert found == [Topic(schema="ufn", layer="ufn_stations", backend="ducklake")]

    # Review builds must skip prod DuckLake tables.
    monkeypatch.setattr(source, "TABLE_SUFFIX", "_review")
    assert source._discover_ducklake() == []


def test_related_ducklake_child_and_daily_summary_end_to_end(tmp_path, monkeypatch):
    db_path = tmp_path / "warehouse.duckdb"
    _seed_ducklake_db(db_path)
    monkeypatch.setattr(ducklake, "CATALOG_DSN", "host=localhost dbname=test")
    monkeypatch.setattr(ducklake, "attach", _attach_local(db_path))
    monkeypatch.setattr(related, "DUCKLAKE_SCHEMAS", ("ufn",))

    uploaded: dict[str, Path] = {}

    def fake_upload(local, path, **k):
        out = tmp_path / Path(path).name
        shutil.copy2(local, out)
        uploaded[path] = out
        return {}

    monkeypatch.setattr(related.gcs, "upload", fake_upload)
    monkeypatch.setattr(related.stac, "file_fields", lambda meta: {})

    con = duckdb.connect()
    try:
        assert related._ducklake_child_exists(con, "ufn", "ufn_readings") is True
        assert related._ducklake_child_exists(con, "ufn", "nonexistent") is False
        assert related._ducklake_child_exists(con, "hazards", "ufn_readings") is False

        rel = {"sourceColumn": "site_id", "targetDomainTopic": "ufn_stations", "targetColumn": "site_id"}
        child_asset = related._materialize_child(
            con, "ufn_readings", "ufn", "UFN Readings", rel,
            {"site_id": {"type": "VARCHAR"}, "ts_utc": {"type": "TIMESTAMPTZ"}},
            "ufn_stations", backend="ducklake",
        )
        assert child_asset is not None
        child_key = next(k for k in uploaded if k.endswith("/ufn_readings.parquet"))
        raw_rows = con.execute(
            f"SELECT site_id, ts_utc FROM read_parquet('{uploaded[child_key].as_posix()}')"
        ).fetchall()
        # Sorted by (site_id, ts_utc)
        assert raw_rows == sorted(raw_rows)
        assert len(raw_rows) == 9

        summary_asset = related._materialize_summary(
            con, "ufn_readings", "ufn", "UFN Readings", rel, "ufn_stations", backend="ducklake",
        )
        assert summary_asset is not None
        assert summary_asset["table:row_count"] == 4
        assert summary_asset["table:primary_key"] == ["site_id", "logger_id", "ts_utc"]
        assert summary_asset["ugs:summary"] == {
            "of": "ufn_readings", "period": "P1D", "method": "mean", "count_column": "n_records",
        }
        col_names = [c["name"] for c in summary_asset["table:columns"]]
        # Only declared scientific measures included (no FC_QC, no WD!).
        assert col_names == ["site_id", "logger_id", "ts_utc", "FC_mass", "LE", "n_records"]
        assert [(c["name"], c["type"]) for c in summary_asset["table:columns"]] == [
            ("site_id", "string"),
            ("logger_id", "string"),
            ("ts_utc", "date"),
            ("FC_mass", "number"),
            ("LE", "number"),
            ("n_records", "integer"),
        ]

        sum_key = next(k for k in uploaded if k.endswith("/ufn_readings_daily.parquet"))
        daily_rows = con.execute(
            f"SELECT site_id, logger_id, ts_utc, FC_mass, LE, n_records "
            f"FROM read_parquet('{uploaded[sum_key].as_posix()}') ORDER BY site_id, logger_id, ts_utc"
        ).fetchall()
        # Verify UTC calendar-day bucketing (00:30 UTC on 2026-07-01 stays on 2026-07-01, NOT 06-30!).
        # ogden-bay's two loggers stay apart: one mean of 15 and one of 60, never a mixed 37.5.
        assert daily_rows == [
            ("ogden-bay", "flux_csformat", dt.date(2026, 7, 1), 15.0, 150.0, 2),
            ("ogden-bay", "flux_csformat-2", dt.date(2026, 7, 1), 60.0, 600.0, 2),
            ("wellington", "flux_csformat", dt.date(2026, 7, 1), 3.0, 30.0, 3),
            ("wellington", "flux_csformat", dt.date(2026, 7, 2), 3.0, 30.0, 2),
        ]
    finally:
        con.close()


def test_related_resolve_end_to_end_with_ducklake_child(tmp_path, monkeypatch):
    db_path = tmp_path / "warehouse.duckdb"
    _seed_ducklake_db(db_path)
    monkeypatch.setattr(ducklake, "CATALOG_DSN", "host=localhost dbname=test")
    monkeypatch.setattr(ducklake, "attach", _attach_local(db_path))
    monkeypatch.setattr(related, "DUCKLAKE_SCHEMAS", ("ufn",))
    monkeypatch.setattr(related.source, "_connect", lambda: duckdb.connect())
    monkeypatch.setattr(related.gcs, "upload", lambda local, path, **k: {})
    monkeypatch.setattr(related.stac, "file_fields", lambda meta: {})

    def fake_pg(con, sql):
        if "domain_topic =" in sql:
            return [("[]",)]
        return [(
            "ufn_readings", "ufn", "Utah Flux Network Readings",
            '{"site_id": {"type": "VARCHAR"}, "ts_utc": {"type": "TIMESTAMPTZ"}}',
            '[{"sourceColumn": "site_id", "targetDomainTopic": "ufn_stations", "targetColumn": "site_id"}]',
            "site_id,logger_id,ts_utc",
        )]

    monkeypatch.setattr(related, "_pg", fake_pg)
    out = related.resolve(Topic(schema="ufn", layer="ufn_stations", backend="ducklake"))
    assert set(out["assets"]) == {"ufn_readings", "ufn_readings_daily"}
    assert out["assets"]["ufn_readings"]["table:primary_key"] == ["site_id", "logger_id", "ts_utc"]
    assert out["assets"]["ufn_readings_daily"]["table:row_count"] == 4


def test_rows_per_group_does_not_collide_with_column_named_u(tmp_path, monkeypatch):
    """Eddy-covariance tables have a wind-vector column `U`; row width alias must not collide."""
    db_path = tmp_path / "wind.duckdb"
    con_init = duckdb.connect(db_path.as_posix())
    con_init.execute("CREATE SCHEMA ufn")
    con_init.execute(
        "CREATE TABLE ufn.wind (site_id VARCHAR, U DOUBLE, payload VARCHAR)"
    )
    con_init.execute("INSERT INTO ufn.wind VALUES ('bluff', NULL, repeat('x', 4000))")
    con_init.close()

    monkeypatch.setattr(ducklake, "CATALOG_DSN", "host=localhost dbname=test")
    monkeypatch.setattr(ducklake, "attach", _attach_local(db_path))

    con = duckdb.connect()
    try:
        ducklake.attach(con)
        rg = related._rows_per_group(con, "ufn", "wind", backend="ducklake")
        # Wide ~4 KB row must size to ~2000 rows, NOT fall back to ROW_GROUP_MAX (122880).
        assert rg < 5000
    finally:
        con.close()


def test_stream_ducklake_fails_loud_on_unstamped_geometry_and_parses_crs(tmp_path, monkeypatch):
    db_path = tmp_path / "crs.duckdb"
    con_init = duckdb.connect(db_path.as_posix())
    con_init.execute("INSTALL spatial; LOAD spatial;")
    con_init.execute("CREATE SCHEMA ufn")
    con_init.execute("CREATE TABLE ufn.unstamped AS SELECT 'a' AS id, ST_Point(-111.0, 40.0) AS geom")
    con_init.execute(
        "CREATE TABLE ufn.zero_epsg AS SELECT 'a' AS id, 0 AS target_epsg, ST_Point(-111.0, 40.0) AS geom"
    )
    con_init.execute(
        "CREATE TABLE ufn.stamped AS SELECT 'a' AS id, 4326 AS target_epsg, ST_Point(-111.0, 40.0) AS geom"
    )
    con_init.close()

    assert source._epsg_from_geom_type("GEOMETRY('OGC:CRS84')") == 4326
    assert source._epsg_from_geom_type("GEOMETRY('EPSG:4326')") == 4326
    assert source._epsg_from_geom_type("GEOMETRY('EPSG:26912')") == 26912
    assert source._epsg_from_geom_type("GEOMETRY") == 0

    monkeypatch.setattr(ducklake, "CATALOG_DSN", "host=localhost dbname=test")
    monkeypatch.setattr(ducklake, "attach", _attach_local(db_path))

    # Bare GEOMETRY with no target_epsg column must fail loud (SRID 0 guard).
    with pytest.raises(duckdb.Error, match="SRID 0"):
        source.stream_transformed(Topic(schema="ufn", layer="unstamped", backend="ducklake"))

    # Explicit target_epsg = 0 must also fail loud.
    with pytest.raises(duckdb.Error, match="SRID 0"):
        source.stream_transformed(Topic(schema="ufn", layer="zero_epsg", backend="ducklake"))

    # Explicit target_epsg = 4326 succeeds cleanly.
    con, view = source.stream_transformed(Topic(schema="ufn", layer="stamped", backend="ducklake"))
    try:
        assert con.execute(f"SELECT count(*) FROM {view}").fetchone() == (1,)
    finally:
        con.close()


def test_discover_and_related_propagate_ducklake_errors_when_configured(monkeypatch):
    monkeypatch.setattr(ducklake, "CATALOG_DSN", "host=localhost dbname=test")
    monkeypatch.setattr(ducklake, "attach", lambda con: (_ for _ in ()).throw(RuntimeError("auth failed")))
    monkeypatch.setattr(source, "TABLE_SUFFIX", "_current")
    monkeypatch.setattr(source, "DUCKLAKE_SCHEMAS", ("ufn",))
    monkeypatch.setattr(related, "DUCKLAKE_SCHEMAS", ("ufn",))

    with pytest.raises(RuntimeError, match="auth failed"):
        source._discover_ducklake()

    con = duckdb.connect()
    try:
        with pytest.raises(RuntimeError, match="auth failed"):
            related._ducklake_child_exists(con, "ufn", "ufn_readings")
    finally:
        con.close()


def test_ufn_schema_present_in_ducklake_schemas():
    assert "ufn" in topics.DUCKLAKE_SCHEMAS
