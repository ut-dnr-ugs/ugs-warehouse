"""Tests for UFN readings compaction and STAC related asset generation."""
from __future__ import annotations

import os
import tempfile
from unittest.mock import MagicMock

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from ugs_warehouse.core import config, gcs
from ugs_warehouse.vector import related, ufn_readings
from ugs_warehouse.vector.topics import Topic


def test_related_asset_shape():
    """Verify related_asset builds strict STAC asset with Table extension and foreign key."""
    meta = gcs.FileMeta(size=12345, checksum="sha256:abc")
    cols = [
        {"name": "site_id", "type": "VARCHAR", "description": "Tower identifier"},
        {"name": "timestamp", "type": "TIMESTAMP", "description": "Timestamp in UTC"},
        {"name": "FC_mass", "type": "DOUBLE", "description": "CO2 flux"},
    ]
    asset = ufn_readings.related_asset(meta=meta, cols=cols, row_count=100)

    assert asset["href"] == config.public_url(ufn_readings.REL_PATH)
    assert asset["type"] == config.PARQUET_MIME
    assert asset["roles"] == ["data", "related"]
    assert asset["file:size"] == 12345
    assert asset["file:checksum"] == "sha256:abc"
    assert asset["table:row_count"] == 100
    assert asset["table:columns"] == cols

    fks = asset["ugs:foreign_keys"]
    assert len(fks) == 1
    assert fks[0]["fields"] == ["site_id"]
    assert fks[0]["reference"]["resource"] == "ufn_flux_stations"
    assert fks[0]["reference"]["fields"] == ["site_id"]


def test_resolve_readings_asset_when_missing(monkeypatch):
    """When the compacted parquet does not exist in GCS, return empty asset dict."""
    monkeypatch.setattr(gcs, "get_file_meta", lambda path: None)
    assert ufn_readings.resolve_readings_asset() == {}


def test_resolve_readings_asset_from_json_sidecar(monkeypatch):
    """When the JSON metadata sidecar exists, read columns and row count from it directly."""
    import json

    sidecar_data = {
        "row_count": 500,
        "columns": [
            {"name": "site_id", "type": "string"},
            {"name": "timestamp", "type": "timestamp"},
        ],
    }
    monkeypatch.setattr(gcs, "get_file_meta", lambda path: gcs.FileMeta(size=1234, checksum="h1"))
    monkeypatch.setattr(gcs, "get_bytes", lambda path: json.dumps(sidecar_data).encode("utf-8"))

    res = ufn_readings.resolve_readings_asset()
    assert "ufn_flux_readings" in res
    asset = res["ufn_flux_readings"]
    assert asset["file:size"] == 1234
    assert asset["table:row_count"] == 500
    assert len(asset["table:columns"]) == 2
    assert asset["table:columns"][0]["name"] == "site_id"


def test_resolve_readings_asset_fallback_duckdb(monkeypatch):
    """When JSON sidecar is absent, fallback to reading Parquet metadata via DuckDB."""
    monkeypatch.setattr(gcs, "get_file_meta", lambda path: gcs.FileMeta(size=999, checksum="hash"))
    monkeypatch.setattr(gcs, "get_bytes", MagicMock(side_effect=FileNotFoundError))

    mock_con = MagicMock()
    mock_con.execute.return_value.fetchone.return_value = [1]
    mock_con.execute.return_value.fetchall.return_value = [
        ("site_id", "VARCHAR"),
        ("timestamp", "TIMESTAMP"),
        ("FC_mass", "DOUBLE"),
    ]
    monkeypatch.setattr(duckdb, "connect", lambda: mock_con)

    res = ufn_readings.resolve_readings_asset()
    assert "ufn_flux_readings" in res
    asset = res["ufn_flux_readings"]
    assert asset["file:size"] == 999
    assert asset["table:row_count"] == 1
    col_names = [c["name"] for c in asset["table:columns"]]
    assert "site_id" in col_names
    assert "timestamp" in col_names
    assert "FC_mass" in col_names


def test_related_resolve_hooks_ufn_readings(monkeypatch):
    """related.resolve() includes ufn_flux_readings asset when topic is ufn_flux_stations."""
    topic = Topic(schema="ufn", layer="ufn_flux_stations_current")

    # Mock source._connect so no real Postgres connection is needed
    monkeypatch.setattr(
        "ugs_warehouse.vector.source._connect",
        lambda: MagicMock(execute=lambda *a: MagicMock(fetchall=lambda: []))
    )
    # Mock ufn_readings.resolve_readings_asset
    dummy_asset = {"ufn_flux_readings": {"roles": ["data", "related"]}}
    monkeypatch.setattr(ufn_readings, "resolve_readings_asset", lambda: dummy_asset)

    resolved = related.resolve(topic)
    assert "ufn_flux_readings" in resolved["assets"]
    assert resolved["assets"]["ufn_flux_readings"]["roles"] == ["data", "related"]


def test_compact_readings_deduplication_and_normalization():
    """Verify DuckDB compaction extracts site_id, normalizes timestamps, and deduplicates."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create 2 mock parquet files with overlap in separate subdirectories
        dir1 = os.path.join(tmpdir, "station=wellington")
        dir2 = os.path.join(tmpdir, "wellington")
        os.makedirs(dir1, exist_ok=True)
        os.makedirs(dir2, exist_ok=True)

        file1 = os.path.join(dir1, "data1.parquet")
        file2 = os.path.join(dir2, "data2.parquet")

        table1 = pa.table({
            "_ts": ["2026-08-01 12:00:00", "2026-08-01 12:30:00"],
            "_record_no": [1, 2],
            "FC_mass": [1.1, 2.2],
            "LE": [10.0, 20.0],
        })
        pq.write_table(table1, file1)

        # file2 has overlapping timestamp "2026-08-01 12:30:00" with updated LE
        table2 = pa.table({
            "_ts": ["2026-08-01 12:30:00", "2026-08-01 13:00:00"],
            "FC_mass": [2.2, 3.3],
            "LE": [25.0, 30.0],
        })
        pq.write_table(table2, file2)

        con = duckdb.connect()
        probe = con.execute(
            "DESCRIBE SELECT * FROM read_parquet(?, filename=true, union_by_name=true) LIMIT 0",
            [[file1, file2]],
        ).fetchall()
        has_rec = any(r[0] == "_record_no" for r in probe)
        rec_select = "TRY_CAST(_record_no AS BIGINT) AS record_no," if has_rec else ""
        exclude_cols = "(filename, _ts, _record_no)" if has_rec else "(filename, _ts)"

        con.execute(
            f"""
            CREATE TEMPORARY TABLE raw_stage AS
            SELECT
                CASE
                    WHEN filename LIKE '%station=%' THEN regexp_extract(filename, 'station=([^/]+)', 1)
                    WHEN filename LIKE 'gs://%' THEN regexp_extract(filename, 'gs://[^/]+/([^/]+)/', 1)
                    ELSE regexp_extract(filename, '([^/]+)/[^/]+$', 1)
                END AS site_id,
                TRY_CAST(_ts AS TIMESTAMP) AS timestamp,
                {rec_select}
                filename,
                * EXCLUDE {exclude_cols}
            FROM read_parquet(?, filename=true, union_by_name=true);
            """,
            [[file1, file2]],
        )

        con.execute(
            """
            CREATE TEMPORARY TABLE compacted_readings AS
            SELECT * EXCLUDE (filename)
            FROM raw_stage
            WHERE site_id IS NOT NULL AND timestamp IS NOT NULL
            QUALIFY ROW_NUMBER() OVER (
                PARTITION BY site_id, timestamp
                ORDER BY filename DESC
            ) = 1
            ORDER BY site_id, timestamp;
            """
        )

        rows = con.execute("SELECT site_id, timestamp, record_no, FC_mass, LE FROM compacted_readings").fetchall()
        # Expect 3 unique timestamps (12:00, 12:30, 13:00)
        assert len(rows) == 3
        assert rows[0][0] == "wellington"
        assert rows[1][0] == "wellington"
        assert rows[2][0] == "wellington"
        # Ordered by timestamp
        assert rows[0][1] < rows[1][1] < rows[2][1]
        # Verify record_no normalized from _record_no (first row had _record_no=1)
        assert rows[0][2] == 1
        # Verify deterministic deduplication kept the latest file's value (25.0 from file2 vs 20.0 from file1)
        assert rows[1][4] == 25.0
        con.close()
