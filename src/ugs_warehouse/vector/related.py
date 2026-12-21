"""Relationships — project the upstream FK registry into the STAC catalog, using standards.

The authoritative foreign keys live in `raw.schema_registry.relationships` (declared/auto-detected
by ugs-ingest, enforced by dbt `relationships` tests). The warehouse does NOT redefine them; it
reads that registry per topic and emits two well-known vocabularies onto the topic's STAC item:

  * STAC `rel:"related"` links — the relationship GRAPH (item ↔ item). STAC Browser renders these.
    This is the STAC-native, fully-spec-compliant part of the relationship.
  * `ugs:foreign_keys` — the JOIN detail (which columns reference what). The FK join detail has no
    STAC extension, so it's a UGS-prefixed custom field (STAC best practice for non-standard fields:
    namespace, don't pollute the root). Value shape mirrors Frictionless Table Schema foreignKeys.
    Placed on the asset that is the FK *source*. Not declared in stac_extensions (no schema to
    resolve) — a prefixed extra field is spec-legal without it.
  * STAC Table extension `table:columns` — standard column description for the related Parquet.
  * A daily summary of an opted-in time-series child (`{child}_daily`): one row per parent and day,
    the mean of each declared measure column, and `n_records`. A popup or chart reads this small
    file; the raw child stays for downloads. Children opt in explicitly via `DAILY_SUMMARIES` so
    non-time-series tables never publish unintended rollups, and the summary still requires at least
    `_SUMMARY_MIN_RATIO` rows per parent-day so it is truly smaller.

A foreign key is declared on the CHILD pointing at the parent (`targetDomainTopic`). So for a topic
T being ingested we resolve, symmetrically by whether the other end is spatial:
  - T's OUTGOING FKs (T references X). A `ugs:foreign_keys` entry (T's cols → X) always lands on T's
    own data asset; and:
      · spatial X (has its own STAC item): a `related` link to it.
      · aspatial X (no geometry → no item, e.g. a lookup table): materialise X's `_current` table to
        CDN Parquet as a `roles:["data","related"]` asset on T (FK flipped to X → T), the same shape
        as an aspatial child. A `related` link would dangle, since no item is written for X.
  - T's INCOMING FKs (a child references T):
      · spatial child (has its own STAC item): just a `related` link to it.
      · aspatial child (no geometry → no item of its own, e.g. UCRC boxes/photos/attachments):
        materialise the child `_current` table to CDN Parquet as a `roles:["data","related"]` asset
        on T, carrying its own `ugs:foreign_keys` (child → T) + `table:columns`.

`domain_topic` → physical table is `{target_schema}.{domain_topic}_current` (registry columns).
Best-effort throughout: a missing registry / grant / table is logged and skipped, never sinks the
parent ingest (matches `source.read_metadata`).
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass

from ..core import config, gcs, identifiers, stac
from . import ducklake, sink_archive, sink_stac, source
from .topics import DUCKLAKE_SCHEMAS, Backend, Topic

PARQUET_MIME = config.PARQUET_MIME
_GEOM_RE = re.compile(r"geometr|geography", re.IGNORECASE)
_TIME_RE = re.compile(r"^(date|timestamp)", re.IGNORECASE)
_SAMPLE_ROWS = 20_000
_SUMMARY_MIN_RATIO = 2
SUMMARY_SUFFIX = "_daily"
COUNT_COLUMN = "n_records"


@dataclass(frozen=True)
class DailySummarySpec:
    """Explicit opt-in for publishing a `{child}_daily` daily-mean rollup asset.

    Kept declarative rather than inferred from column types so non-time-series tables with ETL
    timestamps (e.g. `loaddate`) or Esri `NUMERIC(38,8)` IDs never silently publish invalid AVG()
    rollups, and additive series that require SUM instead of AVG are never mis-aggregated.
    """

    time_column: str
    measures: tuple[str, ...]
    method: str = "mean"


DAILY_SUMMARIES: dict[str, DailySummarySpec] = {
    "gw_reading": DailySummarySpec(
        time_column="readingdate",
        measures=(
            "measuredlevel",
            "temperature",
            "measureddtw",
            "driftcorrection",
            "waterelevation",
            "conductivity",
        ),
    ),
    "gw_flow": DailySummarySpec(
        time_column="flowdate",
        measures=("discharge",),
    ),
    "ufn_readings": DailySummarySpec(
        time_column="ts_utc",
        measures=(
            "FC_mass",
            "LE",
            "H",
            "NETRAD",
            "SW_IN",
            "SW_OUT",
            "LW_IN",
            "LW_OUT",
            "G",
            "TA_1_1_1",
            "T_SONIC",
            "RH_1_1_1",
            "VPD",
            "PA",
            "WS",
            "USTAR",
        ),
    ),
}


def _q(s: str) -> str:
    """SQL string literal. domain_topic is validated `^[a-z0-9_]+$` upstream, but escape anyway."""
    return "'" + s.replace("'", "''") + "'"


def _pg(con, pg_sql: str) -> list[tuple]:
    """Run native Postgres SQL through the DuckDB postgres scanner (same path as read_metadata)."""
    return con.execute("SELECT * FROM postgres_query(?, ?)", [source.PG_ALIAS, pg_sql]).fetchall()


def _cols(rel: dict, which: str) -> list[str]:
    """Source/target columns of one relationship — composite (`{which}Columns`) or single."""
    arr = rel.get(f"{which}Columns")
    if arr:
        return [c for c in arr if c]
    one = rel.get(f"{which}Column")
    return [one] if one else []


def _foreign_key(rel: dict) -> dict | None:
    """A registry relationship as `stac.foreign_key`: this asset's columns reference the target
    topic's archive. None when the relationship names no columns or target."""
    src, tgt = _cols(rel, "source"), _cols(rel, "target")
    target = rel.get("targetDomainTopic")
    if not (src and tgt and target):
        return None
    return stac.foreign_key(src, target, config.public_url(config.archive_path(target)), tgt)


def _inverted_rel(rel: dict, parent_stem: str) -> dict:
    """The outgoing relationship seen from the TARGET's side: target.cols → parent.cols.

    Materialising an outgoing lookup target as a related asset needs its FK in the asset's own
    (its cols → parent) orientation, so the viewer's click-join filters the lookup by the clicked
    parent row. Shaped as a registry relationship so it feeds `_foreign_key`, and `_materialize_child`
    builds the flipped FK with no special-casing."""
    return {"sourceColumns": _cols(rel, "target"),
            "targetDomainTopic": parent_stem,
            "targetColumns": _cols(rel, "source")}


def _related_link(target_stem: str, schema: str, title: str | None = None) -> dict:
    """`stac.related_link` to a serving-topic item.

    `schema` is the target's mart schema: items are nested per schema, so a link can't be built
    from the stem alone (see `_target_meta`)."""
    return stac.related_link(sink_stac.collection_path(schema), target_stem,
                             stac.human_title(title) or stac.prettify(target_stem))


def _target_meta(con, stems: list[str]) -> dict[str, dict]:
    """{domain_topic: {schema, display, business_schema}} for FK targets, from one registry read.

    Carries enough to address a spatial target's item (schema) and, when the target is aspatial, to
    materialise its `_current` table as a related asset (business_schema drives the geometry check and
    `table:columns`). A target row with no target_schema can be neither addressed nor materialised, so
    `resolve` drops it rather than emit a guessed 404."""
    if not stems:
        return {}
    in_list = ",".join(_q(s) for s in stems)
    rows = _pg(con, "SELECT domain_topic, target_schema, display_name, business_schema::text "
                    f"FROM raw.schema_registry WHERE domain_topic IN ({in_list})")
    meta: dict[str, dict] = {}
    for t, s, display, bs_text in rows:
        if t and s:
            meta[t] = {"schema": s, "display": display,
                       "business_schema": json.loads(bs_text) if bs_text else {}}
    return meta


def _has_geometry(business_schema: dict) -> bool:
    """True if any business-schema column is a geometry/geography type (→ the topic is spatial)."""
    for spec in (business_schema or {}).values():
        t = spec.get("type", "") if isinstance(spec, dict) else spec
        if _GEOM_RE.search(str(t)):
            return True
    return False


def _table_columns(business_schema: dict) -> list[dict]:
    """STAC Table extension `table:columns` from the registry's business_schema."""
    cols: list[dict] = []
    for name, spec in (business_schema or {}).items():
        spec = spec if isinstance(spec, dict) else {}
        col = {"name": name}
        if spec.get("type"):
            col["type"] = str(spec["type"])
        if spec.get("description"):
            col["description"] = spec["description"]
        cols.append(col)
    return cols


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _is_text(col_type: str) -> bool:
    """True for Postgres text/varchar types reported by DuckDB's DESCRIBE."""
    t = str(col_type).upper()
    return t.startswith("VARCHAR") or t == "TEXT"


def _sort_columns(rel: dict, types: dict[str, str]) -> list[str]:
    """The child's FK columns, then its first date/timestamp column in table ordinal order.

    Takes `types` from DESCRIBE rather than `business_schema` because Postgres `jsonb` orders keys
    by length then name, so shorter audit columns (e.g. `loaddate`) would beat `readingdate` and a
    stale registry column could shadow the real timestamp column.
    """
    fk = [c for c in _cols(rel, "source") if c in types]
    when = next((n for n, t in types.items()
                 if n not in fk and _TIME_RE.match(str(t))),
                None)
    return fk + ([when] if when else [])


def _child_table(child_topic: str, backend: Backend) -> str:
    """Physical table name: bare `child_topic` in DuckLake, `{child_topic}_current` in Postgres."""
    return child_topic if backend == "ducklake" else f"{child_topic}_current"


def _catalog_alias(backend: Backend) -> str:
    return ducklake.CATALOG_ALIAS if backend == "ducklake" else source.PG_ALIAS


def _ducklake_child_exists(con, schema: str, child_topic: str) -> bool:
    """True when `child_topic` lives in a Lane B DuckLake schema (`DUCKLAKE_SCHEMAS`)."""
    if schema not in DUCKLAKE_SCHEMAS or not ducklake.CATALOG_DSN:
        return False
    try:
        alias = ducklake.attach(con)
        row = con.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_catalog = ? AND table_schema = ? AND table_name = ?",
            [alias, schema, child_topic],
        ).fetchone()
        return row is not None
    except Exception as e:  # noqa: BLE001 — fall back to Postgres lookup when DuckLake isn't attached
        print(f"related: DuckLake lookup for {schema}.{child_topic} failed ({e}); falling back to Postgres",
              file=sys.stderr)
        return False


def _child_select(schema: str, table: str, order: list[str], text: frozenset[str] = frozenset(),
                  limit: int | None = None, *, backend: Backend = "postgres") -> str:
    """SELECT of a child table sorted for FK + time row-group pruning.

    On Postgres, text keys sort with `COLLATE "C"` (the byte order of Parquet min/max stats).
    On DuckLake (DuckDB), default VARCHAR ordering is already binary/bytewise and `COLLATE "C"`
    does not exist, so collation is omitted.
    """
    fqn = (f"{_ident(ducklake.CATALOG_ALIAS)}.{_ident(schema)}.{_ident(table)}"
           if backend == "ducklake" else f"{_ident(schema)}.{_ident(table)}")
    sql = f"SELECT * FROM {fqn}"
    if order:
        if backend == "postgres":
            sql += " ORDER BY " + ", ".join(
                _ident(c) + (' COLLATE "C"' if c in text else "") for c in order)
        else:
            sql += " ORDER BY " + ", ".join(_ident(c) for c in order)
    return sql + (f" LIMIT {limit}" if limit else "")


def _rows_per_group(con, schema: str, table: str, backend: Backend = "postgres") -> int:
    """Rows per group near sink_archive's byte target, from the average JSON width of a sample.
    JSON runs several times the zstd size, so groups land near 1-2 MB on disk.

    Uses `__ugs_row` (not a single-letter alias like `u`) because DuckDB binds unquoted names
    case-insensitively to columns before table aliases — an eddy-covariance `U` wind column
    would shadow `u` and make `to_json(u)` return NULL.
    """
    sample = _child_select(schema, table, [], limit=_SAMPLE_ROWS, backend=backend)
    if backend == "ducklake":
        row = con.execute(f"SELECT avg(len(to_json(__ugs_row))) FROM ({sample}) __ugs_row").fetchone()
    else:
        row = con.execute("SELECT avg(len(to_json(__ugs_row))) FROM postgres_query(?, ?) __ugs_row",
                          [source.PG_ALIAS, sample]).fetchone()
    return _rows_for_width(float(row[0] or 0) if row else 0.0)


def _rows_for_width(per_row: float) -> int:
    if per_row <= 0:
        return sink_archive.ROW_GROUP_MAX
    return max(sink_archive.ROW_GROUP_MIN,
               min(sink_archive.ROW_GROUP_MAX, int(sink_archive.TARGET_ROW_GROUP_BYTES / per_row)))


def _layout(con, schema: str, table: str, rel: dict, backend: Backend = "postgres"
            ) -> tuple[dict[str, str], list[str], frozenset[str]]:
    """The child's real column types (not the registry's: a stale registry column must not fail
    the COPY), its sort columns that exist, and which of those are text."""
    alias = _catalog_alias(backend)
    types = dict(con.execute(
        f'SELECT column_name, column_type FROM (DESCRIBE {alias}."{schema}"."{table}")'
    ).fetchall())
    order = _sort_columns(rel, types)
    return types, order, frozenset(c for c in order if _is_text(types[c]))


def _attach_ducklake_checked(con) -> str:
    """Attach DuckLake, raising RuntimeError (not SystemExit) if CATALOG_DSN is unset."""
    if not ducklake.CATALOG_DSN:
        raise RuntimeError("DUCKLAKE_CATALOG_DSN is not set")
    return ducklake.attach(con)


@contextmanager
def _ducklake_temp_dir(con, tmp: str):
    """Point DuckDB spill files at `tmp` for the duration of a sort, then reset before `tmp` vanishes."""
    con.execute(f"SET temp_directory = {_q(tmp)};")
    try:
        yield
    finally:
        con.execute("RESET temp_directory;")


def _copy_summary_query(con, select: str, first: str, tmp: str, backend: Backend) -> None:
    if backend == "ducklake":
        con.execute("SET TimeZone = 'UTC';")
        with _ducklake_temp_dir(con, tmp):
            con.execute(f"COPY ({select}) TO '{first}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    else:
        con.execute(
            f"COPY (SELECT * FROM postgres_query({_q(source.PG_ALIAS)}, {_q(select)})) "
            f"TO '{first}' (FORMAT PARQUET, COMPRESSION ZSTD)"
        )


def _summary_select(schema: str, table: str, keys: list[str], when: str, measures: list[str],
                    text: frozenset[str], *, backend: Backend = "postgres") -> str:
    """Daily mean per parent, sorted like the raw child so the FK prunes."""
    k = ", ".join(_ident(c) for c in keys)
    day = f"date_trunc('day', {_ident(when)})::date"
    means = "".join(f", avg({_ident(c)})::double precision AS {_ident(c)}" for c in measures)
    if backend == "ducklake":
        fqn = f"{_ident(ducklake.CATALOG_ALIAS)}.{_ident(schema)}.{_ident(table)}"
        order = k
    else:
        fqn = f"{_ident(schema)}.{_ident(table)}"
        order = ", ".join(_ident(c) + (' COLLATE "C"' if c in text else "") for c in keys)
    return (f"SELECT {k}, {day} AS {_ident(when)}{means}, count(*)::int AS {COUNT_COLUMN} "
            f"FROM {fqn} WHERE {_ident(when)} IS NOT NULL "
            f"GROUP BY {k}, {day} ORDER BY {order}, {day}")


def _materialize_child(con, child_topic: str, schema: str, display: str | None,
                       rel: dict, business_schema: dict, parent_stem: str,
                       backend: Backend = "postgres") -> dict | None:
    """Archive an aspatial related table (Postgres `_current` or Lane B DuckLake) to CDN Parquet;
    return its related STAC asset."""
    table = _child_table(child_topic, backend)
    path = f"{config.ARCHIVE_PREFIX}/{parent_stem}/related/{child_topic}.parquet"
    try:
        # Both come from raw.schema_registry and are interpolated below. `resolve`'s docstring
        # claims domain_topic is validated upstream; nothing here enforces that.
        identifiers.require_identifier("related schema", schema)
        identifiers.require_identifier("related child_topic", child_topic)
        if backend == "ducklake":
            _attach_ducklake_checked(con)
        with tempfile.TemporaryDirectory() as tmp:
            local = os.path.join(tmp, f"{table}.parquet")
            rows = (_rows_per_group(con, schema, table, backend=backend)
                    if backend == "ducklake" else _rows_per_group(con, schema, table))
            types, order, text = (_layout(con, schema, table, rel, backend=backend)
                                  if backend == "ducklake" else _layout(con, schema, table, rel))
            select = (_child_select(schema, table, order, text, backend=backend)
                      if backend == "ducklake" else _child_select(schema, table, order, text))
            if backend == "ducklake":
                con.execute("SET TimeZone = 'UTC';")
                with _ducklake_temp_dir(con, tmp):
                    con.execute(
                        f"COPY ({select}) TO '{local}' "
                        f"(FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE {rows})"
                    )
            else:
                # postgres_query is one ordered stream and COPY keeps insertion order, so the sort holds.
                con.execute(
                    f"COPY (SELECT * FROM postgres_query({_q(source.PG_ALIAS)}, {_q(select)})) "
                    f"TO '{local}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE {rows})"
                )
            meta = gcs.upload(local, path, content_type=PARQUET_MIME, cache_control=gcs.CACHE_MUTABLE)
    except Exception as e:  # noqa: BLE001 — related data is best-effort; never sink the parent
        print(f"[{parent_stem}] related '{child_topic}' ({schema}.{table}) SKIP: {e}")
        return None
    asset = {
        "href": config.public_url(path),
        "type": PARQUET_MIME,
        "roles": ["data", "related"],
        "title": stac.human_title(display) or stac.prettify(child_topic),
        **stac.file_fields(meta),
    }
    fk = _foreign_key(rel)
    if fk:
        asset["ugs:foreign_keys"] = [fk]   # UGS-prefixed: child columns → this parent (Frictionless shape)
    cols = _table_columns(business_schema)
    if cols:
        asset["table:columns"] = cols
    return asset


def _materialize_summary(con, child_topic: str, schema: str, display: str | None,
                         rel: dict, parent_stem: str,
                         backend: Backend = "postgres") -> dict | None:
    """The daily summary of an opted-in time-series child as a related STAC asset, or None when
    the child is not opted in via `DAILY_SUMMARIES`, its configured columns/FK are incomplete, or
    there are too few rows per parent-day for a summary to be smaller."""
    spec = DAILY_SUMMARIES.get(child_topic)
    if spec is None:
        return None
    table = _child_table(child_topic, backend)
    key = f"{child_topic}{SUMMARY_SUFFIX}"
    path = f"{config.ARCHIVE_PREFIX}/{parent_stem}/related/{key}.parquet"
    try:
        identifiers.require_identifier("related schema", schema)
        identifiers.require_identifier("related child_topic", child_topic)
        if backend == "ducklake":
            _attach_ducklake_checked(con)
        types, _order, text = (_layout(con, schema, table, rel, backend=backend)
                               if backend == "ducklake" else _layout(con, schema, table, rel))
        fk_cols = _cols(rel, "source")
        keys = [c for c in fk_cols if c in types]
        if not keys or len(keys) != len(fk_cols):
            return None
        when = spec.time_column
        # A DATE child is already daily; only a timestamp has days to fold.
        if when not in types or not str(types[when]).upper().startswith("TIMESTAMP"):
            return None
        measures = [c for c in spec.measures
                    if c in types and c not in keys and c != when and c != COUNT_COLUMN]
        if not measures:
            return None
        with tempfile.TemporaryDirectory() as tmp:
            local = os.path.join(tmp, f"{key}.parquet")
            first = os.path.join(tmp, f"{key}.first.parquet")
            select = _summary_select(schema, table, keys, when, measures, text, backend=backend)
            _copy_summary_query(con, select, first, tmp, backend)
            days, records = con.execute(
                f"SELECT count(*), coalesce(sum({COUNT_COLUMN}), 0) FROM read_parquet('{first}')").fetchone()
            if not days or records / days < _SUMMARY_MIN_RATIO:
                return None
            # Sampling the width in Postgres would run the whole aggregate twice; the summary is
            # small, so measure it here and rewrite only when it spans more than one row group.
            width = con.execute(
                f"SELECT avg(len(to_json(__ugs_row))) FROM (SELECT * FROM read_parquet('{first}') "
                f"LIMIT {_SAMPLE_ROWS}) __ugs_row"
            ).fetchone()
            rows = _rows_for_width(float(width[0] or 0) if width else 0.0)
            if days <= rows:
                upload_path = first
            else:
                con.execute(f"COPY (SELECT * FROM read_parquet('{first}')) TO '{local}' "
                            f"(FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE {rows})")
                if os.path.exists(first):
                    os.unlink(first)
                upload_path = local
            meta = gcs.upload(upload_path, path, content_type=PARQUET_MIME, cache_control=gcs.CACHE_MUTABLE)
    except Exception as e:  # noqa: BLE001 — a summary is best-effort; the raw child still ships
        print(f"[{parent_stem}] related '{key}' ({schema}.{table}) SKIP: {e}")
        return None
    title = stac.human_title(display) or stac.prettify(child_topic)
    asset = {
        "href": config.public_url(path),
        "type": PARQUET_MIME,
        "roles": ["data", "related"],
        "title": f"{title} (daily mean)",
        "description": (f"One row per {', '.join(keys)} and day: the mean of each measured column and "
                        f"{COUNT_COLUMN}, the readings in that day. The full readings are in "
                        f"`{child_topic}`."),
        "ugs:summary": {"of": child_topic, "period": "P1D", "method": spec.method,
                        "count_column": COUNT_COLUMN},
        "table:row_count": int(days),
        **stac.file_fields(meta),
    }
    fk = _foreign_key(rel)
    if fk:
        asset["ugs:foreign_keys"] = [fk]
    asset["table:columns"] = (
        [{"name": c, "type": stac.table_type(types[c])} for c in keys]
        + [{"name": when, "type": "date"}]
        + [{"name": c, "type": "number", "description": f"Daily mean of {c}"} for c in measures]
        + [{"name": COUNT_COLUMN, "type": "integer", "description": "Readings in the day"}])
    return asset


def _add_lookup(con, result: dict, target: str, meta: dict, rel: dict, stem: str) -> None:
    """Materialise a geometry-less outgoing target once; later FKs to it extend that asset."""
    inv = _inverted_rel(rel, stem)
    existing = result["assets"].get(target)
    if existing is not None:
        fk = _foreign_key(inv)
        if fk:
            existing.setdefault("ugs:foreign_keys", []).append(fk)
    else:
        lookup_backend: Backend = (
            "ducklake" if _ducklake_child_exists(con, meta["schema"], target) else "postgres"
        )
        asset = (
            _materialize_child(con, target, meta["schema"], meta["display"],
                               inv, meta["business_schema"], stem, backend="ducklake")
            if lookup_backend == "ducklake"
            else _materialize_child(con, target, meta["schema"], meta["display"],
                                    inv, meta["business_schema"], stem)
        )
        if asset:
            result["assets"][target] = asset


def _outgoing(con, topic: Topic, stem: str, result: dict) -> None:
    """T's OUTGOING FKs (T is the FK source) → related links + ugs:foreign_keys on T's data asset."""
    out = _pg(con, f"SELECT relationships::text FROM raw.schema_registry "
                   f"WHERE domain_topic = {_q(stem)} LIMIT 1")
    outgoing = json.loads(out[0][0]) if out and out[0][0] else []
    # Resolve every target's schema + geometry up front (one IN-list read, not a per-rel lookup).
    targets = _target_meta(con, [t for r in outgoing
                                 if (t := r.get("targetDomainTopic"))])
    for rel in outgoing:
        fk = _foreign_key(rel)
        if fk:
            result["foreign_keys"].append(fk)
        target = rel.get("targetDomainTopic")
        if not target:
            continue
        meta = targets.get(target)
        if not meta:
            print(f"[{topic.fqn}] related '{target}': no target_schema in the registry, "
                  "skipped (item path is per-schema)")
            continue
        bs = meta["business_schema"]
        if not bs or _has_geometry(bs):
            # Spatial target (its own item), or geometry unconfirmed (no business_schema in the
            # registry): link. Only a CONFIRMED geometry-less target is materialised; doing so on
            # an unconfirmed schema could COPY a spatial table and drop a valid item link, and
            # outgoing targets (parents/lookups) are commonly spatial reference grids.
            result["links"].append(_related_link(target, meta["schema"], meta["display"]))
        else:
            # Confirmed geometry-less target has no STAC item (the pipeline writes items only for
            # spatial topics), so a `related` link would dangle. Materialise its `_current` table
            # as a related-table asset on T instead, the same shape as an aspatial incoming child.
            # Several outgoing FKs can point at the same lookup: materialise it once, then append
            # each relationship's flipped FK to that one asset (re-COPYing would repeat the DB read
            # and GCS upload, and an overwrite would keep only the last FK).
            _add_lookup(con, result, target, meta, rel, stem)


def _add_child(con, topic: Topic, stem: str, result: dict, row: tuple) -> None:
    """One incoming child into `result`: a link when spatial, else a related-table asset."""
    child_topic, tgt_schema, display, bs_text, rel_text = row
    child_rels = json.loads(rel_text) if rel_text else []
    rel = next((r for r in child_rels if r.get("targetDomainTopic") == stem), None)
    if rel is None:
        return
    business_schema = json.loads(bs_text) if bs_text else {}
    if _has_geometry(business_schema):
        # Spatial child has its own STAC item — link to it; its own asset carries the FK.
        # `target_schema` here is the child's own serving schema (same column the
        # materialise path reads), which is exactly the child item's collection.
        if not tgt_schema:
            print(f"[{topic.fqn}] related '{child_topic}': no target_schema — link skipped")
            return
        result["links"].append(_related_link(child_topic, tgt_schema, display))
        return
    child_backend: Backend = "ducklake" if _ducklake_child_exists(con, tgt_schema, child_topic) else "postgres"
    asset = (
        _materialize_child(con, child_topic, tgt_schema, display, rel,
                           business_schema, stem, backend="ducklake")
        if child_backend == "ducklake"
        else _materialize_child(con, child_topic, tgt_schema, display, rel,
                                business_schema, stem)
    )
    if asset:
        result["assets"][child_topic] = asset
        summary = (
            _materialize_summary(con, child_topic, tgt_schema, display, rel, stem,
                                 backend="ducklake")
            if child_backend == "ducklake"
            else _materialize_summary(con, child_topic, tgt_schema, display, rel, stem)
        )
        if summary:
            result["assets"][child_topic + SUMMARY_SUFFIX] = summary


def _incoming(con, topic: Topic, stem: str, result: dict) -> None:
    """T's INCOMING FKs: children whose relationships reference T (jsonb containment)."""
    contains = '[{"targetDomainTopic": ' + json.dumps(stem) + "}]"
    kids = _pg(con,
               "SELECT domain_topic, target_schema, display_name, "
               "business_schema::text, relationships::text FROM raw.schema_registry "
               f"WHERE relationships @> {_q(contains)}::jsonb")
    for row in kids:
        _add_child(con, topic, stem, result, row)


def resolve(topic: Topic) -> dict:
    """Registry-driven relationships for `topic`, as standard STAC/Frictionless pieces:

        {"assets": {key: asset}, "links": [related_link, ...], "foreign_keys": [fk, ...]}

    `assets` merge into the item's assets, `links` into its links, `foreign_keys` onto the item's
    own `data` asset. Empty pieces when the registry/grant/relationships are absent (incremental).
    """
    empty = {"assets": {}, "links": [], "foreign_keys": []}
    stem = topic.stem
    con = source._connect()
    try:
        result: dict = {"assets": {}, "links": [], "foreign_keys": []}
        _outgoing(con, topic, stem, result)
        _incoming(con, topic, stem, result)
        return result
    except Exception as e:  # noqa: BLE001 — relationships never block the parent ingest
        print(f"[{topic.fqn}] relationships SKIP: {e}")
        return empty
    finally:
        con.close()
