"""Utah Flux Network 30-minute readings compaction and STAC asset generator.

The bronze layer (ut-dnr-ugs-ufn-raw) receives tiny 24-record Parquet files every 12 hours from
ufn-pull-all. This module compacts those files into a unified gold-layer Parquet on the warehouse
CDN bucket, deduplicating on (site_id, timestamp), and attaching the result to the
ufn_flux_stations STAC item as an aspatial related asset.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import tempfile

import duckdb
import obstore as obs
from obstore.store import GCSStore

from ..core import config, gcs, stac

log = logging.getLogger("ugs-warehouse.ufn")

RAW_BUCKET = os.environ.get("UFN_RAW_BUCKET", "ut-dnr-ugs-ufn-raw")
ASSET_KEY = "ufn_flux_readings"
TARGET_TOPIC = "ufn_flux_stations"
REL_PATH = f"{config.ARCHIVE_PREFIX}/{TARGET_TOPIC}/related/{ASSET_KEY}.parquet"

# Standard descriptions for core flux variables in Frictionless Table Schema
_COLUMN_DESCRIPTIONS: dict[str, str] = {
    "site_id": "Tower identifier matching ufn_flux_stations.site_id",
    "timestamp": "Timestamp of the 30-minute measurement window in UTC",
    "record_no": "Original datalogger sequence record number",
    "FC_mass": "CO2 flux (mg / m^2 / s)",
    "FC_QC": "CO2 flux quality control flag (0=best, 1=good, 2=poor)",
    "FC_samples": "Number of high-frequency samples in the CO2 flux calculation",
    "LE": "Latent heat flux (W / m^2)",
    "LE_QC": "Latent heat flux quality control flag",
    "LE_samples": "Number of high-frequency samples in the LE calculation",
    "H": "Sensible heat flux (W / m^2)",
    "H_QC": "Sensible heat flux quality control flag",
    "H_samples": "Number of high-frequency samples in the H calculation",
    "NETRAD": "Net radiation (W / m^2)",
    "G": "Soil heat flux (W / m^2)",
    "SG": "Storage heat flux (W / m^2)",
    "energy_closure": "Energy balance closure ratio",
    "Bowen_ratio": "Bowen ratio (H / LE)",
    "TAU": "Momentum flux (kg / m / s^2)",
    "TAU_QC": "Momentum flux quality control flag",
    "USTAR": "Friction velocity (m / s)",
    "TKE": "Turbulent kinetic energy (m^2 / s^2)",
    "TA_1_1_1": "Air temperature at primary height (deg C)",
    "RH_1_1_1": "Relative humidity at primary height (%)",
    "T_DP_1_1_1": "Dew point temperature (deg C)",
    "PA": "Atmospheric pressure (kPa)",
    "VPD": "Vapor pressure deficit (kPa)",
    "WS": "Mean horizontal wind speed (m / s)",
    "WD": "Mean wind direction (degrees)",
    "WS_MAX": "Maximum wind gust speed (m / s)",
    "CO2_density": "Mean CO2 density (mg / m^3)",
    "H2O_density": "Mean H2O density (g / m^3)",
    "SW_IN": "Incoming shortwave radiation (W / m^2)",
    "SW_OUT": "Outgoing shortwave radiation (W / m^2)",
    "LW_IN": "Incoming longwave radiation (W / m^2)",
    "LW_OUT": "Outgoing longwave radiation (W / m^2)",
    "TS_1_1_1": "Soil temperature probe 1 (deg C)",
    "SWC_1_1_1": "Volumetric soil water content probe 1 (m^3 / m^3)",
}


def list_raw_files(bucket: str = RAW_BUCKET) -> list[str]:
    """List all Flux_CSFormat Parquet files in the raw bucket using obstore (ADC auth)."""
    store = GCSStore(bucket)
    paths = []
    for batch in obs.list(store):
        for e in batch:
            if e["path"].endswith(".parquet") and "Flux_CSFormat" in e["path"] and e["size"] > 0:
                paths.append(f"gs://{bucket}/{e['path']}")
    log.info("Found %d Flux_CSFormat files in gs://%s", len(paths), bucket)
    return paths


def _setup_duckdb_gcs(con: duckdb.DuckDBPyConnection) -> None:
    """Register the obstore fsspec adapter on DuckDB for ADC-authenticated GCS reads."""
    from fsspec import filesystem
    from obstore.fsspec import register as register_obstore

    register_obstore("gs")
    con.register_filesystem(filesystem("gs"))


def _table_columns(con: duckdb.DuckDBPyConnection, table_name: str) -> list[dict]:
    """Generate STAC Table extension columns metadata from a DuckDB table."""
    schema_info = con.execute(f"DESCRIBE {table_name}").fetchall()
    columns = []
    for col_name, col_type, *_ in schema_info:
        entry: dict[str, str] = {"name": col_name, "type": stac.table_type(str(col_type))}
        desc = _COLUMN_DESCRIPTIONS.get(col_name)
        if desc:
            entry["description"] = desc
        columns.append(entry)
    return columns


def compact_readings(
    bucket: str = RAW_BUCKET,
    dest_path: str = REL_PATH,
    *,
    dry_run: bool = False,
    limit: int | None = None,
) -> tuple[gcs.FileMeta | None, int, list[dict]]:
    """Compact raw readings into a single ZSTD Parquet file on GCS.

    Returns:
        (file_meta, row_count, table_columns)
    """
    files = list_raw_files(bucket)
    if limit is not None and limit > 0:
        files = files[:limit]

    if not files:
        log.warning("No raw files found in gs://%s to compact", bucket)
        return None, 0, []

    con = duckdb.connect()
    try:
        max_mem = os.environ.get("DUCKDB_MAX_MEMORY", "128MB")
        con.execute(f"SET max_memory='{max_mem}';")
        _setup_duckdb_gcs(con)

        # Read and normalize: extract site_id, normalize timestamp, deduplicate on (site_id, timestamp)
        log.info("Compacting %d raw files with DuckDB...", len(files))
        escaped_paths = [p.replace("'", "''") for p in files]
        file_list_sql = "[" + ", ".join(f"'{p}'" for p in escaped_paths) + "]"
        probe = con.execute(
            f"DESCRIBE SELECT * FROM read_parquet({file_list_sql}, filename=true, union_by_name=true) LIMIT 0"
        ).fetchall()
        has_rec = any(r[0] == "_record_no" for r in probe)
        rec_select = "TRY_CAST(_record_no AS BIGINT) AS record_no," if has_rec else ""
        exclude_cols = "(filename, _ts, _record_no)" if has_rec else "(filename, _ts)"

        con.execute(
            f"""
            CREATE TEMPORARY VIEW raw_stage AS
            SELECT
                NULLIF(CASE
                    WHEN filename LIKE '%station=%' THEN regexp_extract(filename, 'station=([^/]+)', 1)
                    ELSE regexp_extract(filename, '([^/]+)/[^/]+$', 1)
                END, '') AS site_id,
                TRY_CAST(_ts AS TIMESTAMP) AS timestamp,
                {rec_select}
                filename,
                * EXCLUDE {exclude_cols}
            FROM read_parquet({file_list_sql}, filename=true, union_by_name=true);
            """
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

        row_count = con.execute("SELECT count(*) FROM compacted_readings").fetchone()[0]
        stations = con.execute(
            "SELECT site_id, count(*), min(timestamp), max(timestamp) "
            "FROM compacted_readings GROUP BY site_id ORDER BY site_id"
        ).fetchall()
        log.info("Compacted into %d rows across %d stations", row_count, len(stations))
        for st, cnt, min_t, max_t in stations:
            log.info("  %s: %d rows (%s to %s)", st, cnt, min_t, max_t)

        cols = _table_columns(con, "compacted_readings")

        file_meta = None
        if not dry_run and row_count > 0:
            with tempfile.TemporaryDirectory() as tmpdir:
                local_parquet = os.path.join(tmpdir, "ufn_flux_readings.parquet")
                con.execute(
                    f"COPY compacted_readings TO '{local_parquet}' (FORMAT PARQUET, COMPRESSION ZSTD)"
                )
                file_meta = gcs.upload(
                    local_parquet,
                    dest_path,
                    content_type=config.PARQUET_MIME,
                    cache_control=gcs.CACHE_MUTABLE,
                )
                log.info(
                    "Uploaded %s to gs://%s/%s (%d bytes)",
                    local_parquet,
                    config.BUCKET,
                    dest_path,
                    file_meta.size if file_meta else 0,
                )

                # Upload a tiny JSON sidecar with metadata to avoid pyarrow dependency in the read path
                meta_path = dest_path.replace(".parquet", ".json")
                gcs.put_bytes(
                    json.dumps({"row_count": row_count, "columns": cols}).encode("utf-8"),
                    meta_path,
                    content_type="application/json",
                    cache_control=gcs.CACHE_MUTABLE,
                )
                log.info("Uploaded metadata sidecar to gs://%s/%s", config.BUCKET, meta_path)
    finally:
        con.close()

    return file_meta, row_count, cols


def related_asset(
    meta: gcs.FileMeta | None = None,
    cols: list[dict] | None = None,
    row_count: int | None = None,
    dest_path: str = REL_PATH,
) -> dict:
    """Build the STAC asset dict for ufn_flux_readings to attach to ufn_flux_stations."""
    parent_stem = TARGET_TOPIC
    parent_href = config.public_url(config.archive_path(parent_stem))
    asset: dict = {
        "href": config.public_url(dest_path),
        "type": config.PARQUET_MIME,
        "roles": ["data", "related"],
        "title": "Utah Flux Network 30-Minute Readings",
        "description": (
            "Consolidated 30-minute meteorological and eddy-covariance flux time series "
            "for Utah Flux Network stations."
        ),
        "ugs:foreign_keys": [
            stac.foreign_key(["site_id"], parent_stem, parent_href, ["site_id"])
        ],
    }
    if meta is not None:
        asset.update(stac.file_fields(meta))
    if cols:
        asset["table:columns"] = cols
    if row_count is not None and row_count > 0:
        asset["table:row_count"] = row_count
    return asset


def resolve_readings_asset() -> dict[str, dict]:
    """Called during STAC item resolution: return the readings asset if the compacted file exists."""
    meta = gcs.get_file_meta(REL_PATH)
    if meta is None:
        return {}

    cols = None
    row_count = None

    # Try reading from the lightweight JSON sidecar first to avoid DuckDB scan
    meta_path = REL_PATH.replace(".parquet", ".json")
    try:
        payload = json.loads(gcs.get_bytes(meta_path))
        cols = payload.get("columns")
        row_count = payload.get("row_count")
    except FileNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001
        log.warning("Failed to read JSON metadata sidecar for %s: %s", meta_path, e)

    # Fallback to DuckDB if the sidecar is missing or unreadable
    if cols is None or row_count is None:
        try:
            con = duckdb.connect()
            try:
                max_mem = os.environ.get("DUCKDB_MAX_MEMORY", "128MB")
                con.execute(f"SET max_memory='{max_mem}';")
                _setup_duckdb_gcs(con)
                parquet_url = f"gs://{config.BUCKET}/{REL_PATH}"
                con.execute(f"CREATE TEMPORARY VIEW p_view AS SELECT * FROM read_parquet('{parquet_url}')")
                row_count = con.execute("SELECT count(*) FROM p_view").fetchone()[0]
                cols = _table_columns(con, "p_view")
            finally:
                con.close()
        except Exception as e:  # noqa: BLE001
            log.warning("Failed to read Parquet metadata for %s: %s", REL_PATH, e)

    return {ASSET_KEY: related_asset(meta=meta, cols=cols, row_count=row_count)}


def main() -> None:
    """CLI runner: compact readings on-demand."""
    parser = argparse.ArgumentParser(description="Compact UFN 30-minute readings to warehouse CDN.")
    parser.add_argument("--dry-run", action="store_true", help="Run compaction without uploading")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of raw files to read")
    parser.add_argument("--bucket", default=RAW_BUCKET, help="Raw GCS source bucket")
    parser.add_argument("--output", default=REL_PATH, help="Destination GCS path in warehouse bucket")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    meta, count, _ = compact_readings(
        bucket=args.bucket, dest_path=args.output, dry_run=args.dry_run, limit=args.limit
    )
    if args.dry_run:
        print(f"[dry-run] Compacted {count} rows successfully. Output skipped.")
    else:
        print(f"Compacted {count} rows. File uploaded to {args.output}: {meta}")


if __name__ == "__main__":
    main()
