"""Write the transformed topic to GeoParquet on GCS — native geometry, citable.

Two artifacts per ingest:
  {ARCHIVE_PREFIX}/{stem}/{stem}.parquet               (latest pointer, overwritten -> no-cache)
  {ARCHIVE_PREFIX}/{stem}/{stem}_{YYYYMMDD}.parquet    (dated archive, immutable -> long cache)

The latest pointer is the easy-to-link copy; dated archives are the citable snapshots.
GCS IO + bucket/prefix/CDN come from `core` (shared with the pubs producer).
"""
from __future__ import annotations

import contextlib
import datetime
import json
import logging
import os
import tempfile
from collections.abc import Iterator

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from ..core import config, gcs, stac, styles
from . import web_mercator
from .topics import Topic

PARQUET_MIME = config.PARQUET_MIME
log = logging.getLogger("ugs-warehouse.ingest")
GEOPARQUET_VERSION = "1.1.0"

# A row group is the smallest unit a range-reading client can fetch, so it floors both the viewer's
# first page and what a clipped export has to download. DuckDB's default (122,880) put
# wetlands_riverine in 2 groups, the larger holding 1.06 GB — a 22-feature AOI still read all of it.
#
# A fixed row count does not bound that, because a row's weight is mostly its geometry and that
# varies by three orders of magnitude across topics: 10,000 rows is ~0.2 MB of points but ~113 MB
# of riverine's polylines. So target BYTES and derive the row count per topic. (DuckDB has
# ROW_GROUP_SIZE_BYTES, but it refuses to run while preserving insertion order, which would throw
# away the hilbert sort that makes the bbox stats prune at all.)
#
# A remote reader pays the store's time to first byte on every range request, so a cold map view is
# bound by how many requests it makes, not by how many bytes. Measured with Map Viewer-like
# sessions against the FeatureServer: 8 MB groups and 256 KiB pages capped at 8192 rows took
# 0.56x the time of 32 MB groups and 64 KiB / 1024-row pages, for 5% more bytes stored. Smaller
# pages were slower (16 KiB: 2.2x) and larger ones no faster (1 MiB: 0.57x, 30% more fetched).
TARGET_ROW_GROUP_BYTES = 8 * 1024**2
ROW_GROUP_MIN = 128          # heavy geometry: a hundred rows is already megabytes
ROW_GROUP_MAX = 122_880      # DuckDB's own default, the ceiling for very light rows
PAGE_BYTES = 256 * 1024      # a few hundred rows of polygon geometry per request
# Caps the pages of narrow columns, the bbox columns among them, which PAGE_BYTES alone lets grow
# to 32,768 doubles.
PAGE_ROWS = 8192

# A statewide map of a heavy layer cannot be drawn from the archive without reading all of it, so
# heavy line and polygon layers also get generalized copies, one per drawing scale. Each tolerance
# is just under a pixel at ArcGIS LOD 11, 9 and 7 in degrees (m/px / 111,320, how the FeatureServer
# reads maxAllowableOffset), and the server reads the coarsest copy at or under the request's.
# Points get none: the server does not simplify them.
OVERVIEW_TOLERANCES = (0.00068, 0.0027, 0.0108)
OVERVIEW_MIN_VERTICES = 1_000_000  # about 16 MB of WKB
OVERVIEW_MIN_SHRINK = 0.7   # a level must be under 70% of the file before it, or it is not written
# The statewide level merges the features of one symbol class in each block of this many pixels, so
# a FeatureServer tile there holds a bounded number of features however dense the layer is.
MERGE_BLOCK_PX = 32
# Heavy layers also get one tile-ready level per web map zoom, readable by any GeoParquet 1.1 tool:
# generalized at the zoom's pixel as the overviews are, in Web Mercator, every coordinate snapped
# to the zoom's pixel grid from the origin, with native GeoArrow geometry and a bbox covering. A
# tile server then neither parses WKB, simplifies nor reprojects; on the snapped grid quantizing
# is integer arithmetic. LODs are ArcGIS's (Map Viewer's): 156543.03 m/px at 0, halving per level.
TILE_LODS = tuple(range(5, 15))
LOD0_RESOLUTION = 156543.03392804097
TILE_MERGE_LOD = 7  # at this LOD and coarser, a level merges per style class as the statewide overview does
# A small layer also gets a GeoJSON copy, which a web map loads in one request from the CDN with no
# server in the path. The cap is on the GeoParquet, about a fifth of the GeoJSON's size.
GEOJSON_MAX_BYTES = 1_000_000
GEOJSON_MIME = "application/geo+json"
# Bump when write or write_overviews changes what they write in a way the settings below miss.
ARCHIVE_BUILD_VERSION = 3


def archive_signature() -> str:
    """Stable string of the archive and overview writer's inputs. Folded into the content
    fingerprint, as the tiling signature is, so a change in HOW a topic is written rebuilds it once
    even when its data has not changed."""
    return "|".join(str(v) for v in (
        f"{stac.ARCHIVE_SIGNATURE_PREFIX}{ARCHIVE_BUILD_VERSION}", GEOPARQUET_VERSION, TARGET_ROW_GROUP_BYTES, ROW_GROUP_MIN,
        ROW_GROUP_MAX, PAGE_BYTES, PAGE_ROWS, *OVERVIEW_TOLERANCES, OVERVIEW_MIN_VERTICES,
        OVERVIEW_MIN_SHRINK, MERGE_BLOCK_PX, *TILE_LODS, TILE_MERGE_LOD))

def _row_group_size(con: duckdb.DuckDBPyConnection, view: str) -> int:
    """Rows per group so a group lands near TARGET_ROW_GROUP_BYTES, from the view's own geometry.

    Sampled, not scanned: the estimate only has to land the order of magnitude. The sample is the
    head of a hilbert-sorted view, so it is one region rather than a spread of them; that is
    adequate where feature complexity is roughly uniform and approximate where it is not.

    `geom` is excluded from the JSON term because to_json() would serialise it again as WKT, and
    charging the geometry twice put the groups at about half the target.
    """
    row = con.execute(
        f"SELECT (SELECT avg(octet_length(ST_AsWKB(geom))) FROM (SELECT geom FROM {view} LIMIT 20000)) "
        f"+ (SELECT avg(coalesce(len(to_json(u)), 0)) "
        f"   FROM (SELECT * EXCLUDE (geom) FROM {view} LIMIT 20000) u)"
    ).fetchone()
    per_row = float(row[0] or 0)
    if per_row <= 0:
        return ROW_GROUP_MAX
    return max(ROW_GROUP_MIN, min(ROW_GROUP_MAX, int(TARGET_ROW_GROUP_BYTES / per_row)))


# ST_GeometryType names → GeoParquet's.
_GEOMETRY_TYPES = {"POINT": "Point", "LINESTRING": "LineString", "POLYGON": "Polygon",
                   "MULTIPOINT": "MultiPoint", "MULTILINESTRING": "MultiLineString",
                   "MULTIPOLYGON": "MultiPolygon", "GEOMETRYCOLLECTION": "GeometryCollection"}


def _geo_metadata(con: duckdb.DuckDBPyConnection, view: str) -> str:
    """The GeoParquet 1.1 `geo` key: WKB in `geom`, the types present, and `bbox` as its covering.
    The CRS is left out, which GeoParquet reads as OGC:CRS84: the transform writes lon/lat WGS84."""
    rows = con.execute(f"SELECT DISTINCT ST_GeometryType(geom)::VARCHAR, ST_HasZ(geom) FROM {view} "
                       f"WHERE geom IS NOT NULL").fetchall()
    types = sorted({_GEOMETRY_TYPES.get(t, t) + (" Z" if z else "") for t, z in rows if t})
    covering = {k: ["bbox", k] for k in ("xmin", "ymin", "xmax", "ymax")}
    return json.dumps({"version": GEOPARQUET_VERSION, "primary_column": "geom", "columns": {
        "geom": {"encoding": "WKB", "geometry_types": types, "covering": {"bbox": covering}}}})


# DuckDB types the pyarrow writer cannot write, or writes differently from DuckDB's COPY: INTERVAL
# fails outright, BIT and BIGNUM come out as raw bytes, and TIMETZ drops its offset. COPY wrote
# HUGEINT as a DOUBLE. UUID and JSON reach arrow as plain strings and are tagged again below.
_AS_TEXT = {"INTERVAL", "BIT", "BIGNUM", "VARINT", "TIME WITH TIME ZONE"}
_AS_DOUBLE = {"HUGEINT", "UHUGEINT"}


def _replacements(con: duckdb.DuckDBPyConnection, view: str) -> tuple[list[str], list[str], list[str]]:
    """REPLACE terms for the archive SELECT, and the UUID and JSON columns to tag."""
    terms, uuids, jsons = ["ST_AsWKB(geom) AS geom"], [], []
    for name, typ, *_ in con.execute(f"DESCRIBE {view}").fetchall():
        col = '"' + name.replace('"', '""') + '"'
        if typ in _AS_TEXT:
            terms.append(f"{col}::VARCHAR AS {col}")
        elif typ in _AS_DOUBLE:
            terms.append(f"{col}::DOUBLE AS {col}")
        elif typ == "UUID":
            terms.append(f"unhex(replace({col}::VARCHAR, '-', '')) AS {col}")
            uuids.append(name)
        elif typ == "JSON":
            jsons.append(name)
    return terms, uuids, jsons


def _tagged(batch: pa.RecordBatch, uuids: list[str], jsons: list[str]) -> pa.RecordBatch:
    """The batch with its UUID and JSON columns as arrow's uuid and json types, which Parquet keeps
    as logical types."""
    cols = {n: pa.ExtensionArray.from_storage(pa.uuid(), batch[n].cast(pa.binary(16))) for n in uuids}
    cols |= {n: pa.ExtensionArray.from_storage(pa.json_(batch[n].type), batch[n]) for n in jsons}
    if not cols:
        return batch
    return pa.RecordBatch.from_arrays([cols.get(n, batch[n]) for n in batch.schema.names],
                                      names=batch.schema.names)


def _copy_geoparquet(con: duckdb.DuckDBPyConnection, view: str, path: str) -> None:
    """Stream the transformed `view` into a GeoParquet file.

    GeoParquet 1.1, written by hand: DuckDB writes 1.0, and its 2.0 (Parquet's native GEOMETRY
    type) does not open in GDAL before 3.12, which is every QGIS release today. The `bbox` struct is
    the 1.1 covering column; its per-row-group min/max lets any spec-aware reader skip row groups on
    a bbox (Portolan PTL-DAT-007, -012).

    The extent also goes out as four plain columns (bbox_xmin/ymin/xmax/ymax), which the viewer
    and ugs-map-viewer already read.

    pyarrow writes it, not DuckDB's COPY, for the page index. Row groups stay at the gpio-recommended
    size, and the page index lets a reader fetch only the ~100-row pages a bbox touches inside one
    (the FeatureServer and the viewer both read with hyparquet, which uses it). Only text and
    integer columns get a dictionary: on the geometry a dictionary page forces a reader back to the
    start of the column chunk, and on floats it makes the file bigger. write_batch_size lets pages
    close near PAGE_BYTES; at the default 1024 every page is at least 1024 rows. PAGE_ROWS caps the
    pages of narrow columns, the bbox columns among them, which PAGE_BYTES alone lets grow too long.
    """
    rows_per_group = _row_group_size(con, view)
    print(f"[archive] row group size: {rows_per_group} rows (~{TARGET_ROW_GROUP_BYTES // 1024**2} MB)")
    geo = _geo_metadata(con, view)
    replace, uuids, jsons = _replacements(con, view)
    batches = con.execute(
        f"SELECT * REPLACE ({', '.join(replace)}), "
        f"ST_XMin(geom) AS bbox_xmin, ST_YMin(geom) AS bbox_ymin, "
        f"ST_XMax(geom) AS bbox_xmax, ST_YMax(geom) AS bbox_ymax, "
        f"{{'xmin': ST_XMin(geom), 'ymin': ST_YMin(geom), 'xmax': ST_XMax(geom), 'ymax': ST_YMax(geom)}} AS bbox "
        f"FROM {view}"
    ).to_arrow_reader(rows_per_group)
    schema = batches.schema
    tags = [(n, pa.uuid()) for n in uuids] + [(n, pa.json_(schema.field(n).type)) for n in jsons]
    for name, typ in tags:
        schema = schema.set(schema.get_field_index(name), pa.field(name, typ))
    schema = schema.with_metadata({"geo": geo})
    dictionary = [f.name for f in schema if f.name != "geom" and (
        pa.types.is_string(f.type) or pa.types.is_large_string(f.type) or pa.types.is_integer(f.type))]
    with pq.ParquetWriter(path, schema, compression="zstd", compression_level=9, write_page_index=True,
                          data_page_size=PAGE_BYTES, max_rows_per_page=PAGE_ROWS, write_batch_size=64,
                          use_dictionary=dictionary) as out:
        for batch in batches:   # one DuckDB batch per row group, so only one is ever in memory
            out.write_table(pa.Table.from_batches([_tagged(batch, uuids, jsons)], schema),
                            row_group_size=rows_per_group)


def _upload(topic: Topic, local: str) -> gcs.FileMeta:
    """Upload a finished GeoParquet as the latest pointer + a dated immutable snapshot."""
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%d")
    base = f"{config.ARCHIVE_PREFIX}/{topic.stem}"
    latest = f"{base}/{topic.stem}.parquet"
    dated = f"{base}/{topic.stem}_{stamp}.parquet"
    meta = gcs.upload(local, latest, content_type=PARQUET_MIME, cache_control=gcs.CACHE_MUTABLE)
    gcs.upload(local, dated, content_type=PARQUET_MIME, cache_control=gcs.CACHE_IMMUTABLE)
    print(f"[{topic.fqn}] archive: {config.public_url(latest)} (+ dated {stamp})")
    return meta  # same bytes both times; the item cites the latest pointer


def is_current(topic: Topic) -> bool:
    """The published archive is in the format `write` makes today: GeoParquet 1.1 with a bbox
    covering and a page index. Skip-unchanged checks this, so an archive from an older writer is
    rebuilt even when its data has not changed. Reads only the Parquet footer."""
    path = config.archive_path(topic.stem)
    try:
        footer = gcs.get_tail(path, 64 * 1024)  # holds the whole footer of any archive we write
        size = int.from_bytes(footer[-8:-4], "little") + 8
        if size > len(footer):
            footer = gcs.get_tail(path, size)
    except FileNotFoundError:
        return False
    footer = footer[-size:]
    with tempfile.NamedTemporaryFile(suffix=".parquet") as f:
        f.write(b"PAR1" + footer)  # DuckDB reads the metadata from the end of the file
        f.flush()
        row = duckdb.sql(f"SELECT decode(value) FROM parquet_kv_metadata('{f.name}') "
                         f"WHERE decode(key) = 'geo'").fetchone()
        meta = pq.read_metadata(f.name)
    geo = json.loads(row[0]) if row else {}
    column = (geo.get("columns") or {}).get(geo.get("primary_column")) or {}
    geom = meta.schema.names.index("geom") if "geom" in meta.schema.names else None
    paged = geom is not None and meta.num_row_groups > 0 and meta.row_group(0).column(geom).has_offset_index
    return (geo.get("version") == GEOPARQUET_VERSION and "bbox" in (column.get("covering") or {})
            and paged)


def _overview_table(con: duckdb.DuckDBPyConnection, view: str, tolerance: float) -> str:
    """Materialize `view` generalized to `tolerance`, in feature_id order; returns the table.

    Rows keep every attribute, so each is the same feature as in the archive. A speck, a feature
    under the tolerance both ways, is drawn as at most a pixel: one per tolerance cell is kept, so
    a dense field of them still shows. A polygon narrower than the tolerance (2 * area / perimeter),
    a stream channel say, folds into a straight dash at the full tolerance, so it gets a quarter of
    it. A shape ST_Simplify collapses keeps its topology instead.

    Both simplifiers can still make a valid ring invalid: ST_SimplifyPreserveTopology has a known
    GEOS edge case where a concave shell's edge sweeps past a small interior hole (the thin branch
    hits this on real data; plain ST_Simplify can too). The result is validated before it is kept,
    so every level, not only the merge, ships a geometry `ST_Union_Agg` can consume."""
    t = float(tolerance)
    speck = f"ST_XMax(geom) - ST_XMin(geom) < {t} AND ST_YMax(geom) - ST_YMin(geom) < {t}"
    thin = f"ST_Dimension(geom) = 2 AND 2 * ST_Area(geom) < {t} * ST_Perimeter(geom)"
    con.execute(f"CREATE OR REPLACE TEMP TABLE {view}_specks AS SELECT arg_max(feature_id, "
                f"ST_XMax(geom) - ST_XMin(geom) + ST_YMax(geom) - ST_YMin(geom)) AS feature_id "
                f"FROM {view} WHERE {speck} "
                f"GROUP BY floor(ST_XMin(geom) / {t}), floor(ST_YMin(geom) / {t})")
    # The speck filter is a join, which does not keep row order; feature_id is the hilbert order.
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE {view}_overview AS SELECT * EXCLUDE (_simple, _picked) "
        f"REPLACE (CASE WHEN NOT ST_IsValid(_picked) THEN "
        f"ST_CollectionExtract(ST_MakeValid(_picked), ST_Dimension(geom) + 1) ELSE _picked END "
        f"AS geom) "
        f"FROM (SELECT *, CASE WHEN {thin} THEN ST_SimplifyPreserveTopology(geom, {t / 4}) "
        f"WHEN ST_IsEmpty(_simple) THEN ST_SimplifyPreserveTopology(geom, {t}) "
        f"ELSE _simple END AS _picked "
        f"FROM (SELECT *, CASE WHEN {thin} THEN NULL ELSE ST_Simplify(geom, {t}) END AS _simple "
        f"FROM {view} WHERE NOT ({speck}) OR feature_id IN (SELECT feature_id FROM {view}_specks))) "
        f"WHERE NOT ST_IsEmpty(geom) ORDER BY feature_id")
    con.execute(f"DROP TABLE {view}_specks")
    return f"{view}_overview"


def _merge_class(item_id: str) -> str | None:
    """What the statewide level merges features by: the default style's field, '' when the style
    draws every feature alike, None when it has classes but no field to tell them apart."""
    render = styles.renders_for(item_id, set())[0].get("default") or {}
    if render.get("field"):
        return str(render["field"])
    return "" if len(render.get("legend") or []) <= 1 else None


def _merge(con: duckdb.DuckDBPyConnection, table: str, tolerance: float, by: str) -> None:
    """Replace `table`'s features of one class in each block with one shape, which keeps the
    attributes of the largest.

    `table` has already been through `_overview_table`, which validates its own output, so this is
    belt-and-suspenders: `ST_Union_Agg` raises on invalid input, and `_merge` has no other caller
    whose geometry is guaranteed valid."""
    b = tolerance * MERGE_BLOCK_PX
    cls = ', "' + by.replace('"', '""') + '"' if by else ""
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE {table}_merged AS SELECT arg_max(feature_id, "
        f"ST_XMax(geom) - ST_XMin(geom) + ST_YMax(geom) - ST_YMin(geom)) AS feature_id, "
        f"ST_Union_Agg(ST_CollectionExtract(ST_MakeValid(geom), ST_Dimension(geom) + 1)) "
        f"AS _merged FROM {table} "
        f"GROUP BY floor(ST_XMin(geom) / {b}), floor(ST_YMin(geom) / {b}){cls}")
    con.execute(
        f"CREATE TEMP TABLE {table}_out AS SELECT * EXCLUDE (_merged) REPLACE (_merged AS geom) "
        f"FROM {table} JOIN {table}_merged USING (feature_id) ORDER BY feature_id")
    con.execute(f"DROP TABLE {table}_merged")
    con.execute(f"DROP TABLE {table}")
    con.execute(f"ALTER TABLE {table}_out RENAME TO {table}")


@contextlib.contextmanager
def _made_valid(topic: Topic, con: duckdb.DuckDBPyConnection, view: str) -> Iterator[str]:
    """`view` with each invalid geometry made valid, for the overview levels; `view` itself when
    every geometry is valid. Its temp table and view are dropped on exit. ST_Union_Agg, which merges the statewide level, raises on invalid
    polygons (a self-intersecting ring), and the level was then left out. ST_MakeValid can return a
    collection of parts of lower dimension too, so only the parts of the geometry's own dimension
    are kept. The archive keeps the geometry as it came.

    One validity pass: the repaired geometries alone go in a temp table, which the view swaps in by
    feature_id, so the levels' several scans neither test validity again nor hold a second copy of
    the layer."""
    try:
        con.execute(
            f"CREATE OR REPLACE TEMP TABLE {view}_fixes AS SELECT feature_id, "
            f"ST_CollectionExtract(ST_MakeValid(geom), ST_Dimension(geom) + 1) AS geom "
            f"FROM {view} WHERE NOT ST_IsValid(geom)")  # a null geometry is neither, and stays out
        invalid = con.execute(f"SELECT count(*) FROM {view}_fixes").fetchone()[0]
        if not invalid:
            yield view
            return
        print(f"[{topic.fqn}] {invalid} invalid geometries made valid for the overview levels")
        con.execute(
            f"CREATE OR REPLACE TEMP VIEW {view}_valid AS SELECT v.* REPLACE (CASE WHEN f.feature_id "
            f"IS NULL THEN v.geom ELSE f.geom END AS geom) FROM {view} v LEFT JOIN {view}_fixes f ON v.feature_id = f.feature_id")
        yield f"{view}_valid"
    finally:
        con.execute(f"DROP VIEW IF EXISTS {view}_valid")
        con.execute(f"DROP TABLE IF EXISTS {view}_fixes")


def lod_resolution(lod: int) -> float:
    """Metres per pixel of a web map zoom: ArcGIS's LOD, a Map Viewer tile's quantization step."""
    return LOD0_RESOLUTION / 2**lod


def _style_fields(item_id: str, columns: list[str]) -> list[str]:
    """The columns the item's styles symbolize by, which a tile level keeps beside feature_id."""
    renders = styles.renders_for(item_id, set())[0]
    fields = {str(r["field"]) for r in renders.values() if r.get("field")}
    return [c for c in columns if c in fields]


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# DuckDB macros for _copy_tile_level: a run of [x, y] pairs snapped to the grid as GeoArrow's
# {x, y} structs, and a run without the points that land on the one before.
_TILE_MACROS = (
    "CREATE OR REPLACE TEMP MACRO tile_snap(run, step) AS "
    "list_transform(run, p -> {'x': round(p[1] / step) * step, 'y': round(p[2] / step) * step})",
    "CREATE OR REPLACE TEMP MACRO tile_dedupe(run) AS list_transform(list_filter("
    "list_zip(run, list_concat([NULL], run[1:-1])), z -> z[2] IS NULL OR z[1] != z[2]), z -> z[1])",
)


def _copy_tile_level(con: duckdb.DuckDBPyConnection, table: str, path: str, lod: int,
                     fields: list[str], polygons: bool) -> int:
    """Write `table`, generalized for `lod`, as a tile-ready GeoParquet level; returns its rows.

    The geometry goes to Web Mercator and through GeoJSON's coordinate arrays into GeoArrow's
    native `multipolygon` or `multilinestring` encoding, each point snapped to the LOD's pixel
    grid. A ring that snaps under four points, or a line under two, is left out. A polygon with no
    ring left (a speck _overview_table kept) is one pixel at its first point, as the FeatureServer
    draws a polygon that simplifies away; a line with no part left is left out. The covering is the bbox grown by half a pixel, so it holds the snapped shape. Rows
    keep feature_id order, which is the archive's hilbert order."""
    for macro in _TILE_MACROS:
        con.execute(macro)
    step, half = lod_resolution(lod), lod_resolution(lod) / 2
    keep = "".join(f", {_quoted(f)}" for f in fields)
    mercator = "ST_Transform(geom, 'EPSG:4326', 'EPSG:3857', always_xy := true)"
    if polygons:
        coords, shape = "'[[[[\"DOUBLE\"]]]]'", (
            "list_filter(list_transform(c, poly -> list_filter(list_transform(poly, r -> "
            f"tile_dedupe(tile_snap(r, {step}))), r -> len(r) >= 4)), poly -> len(poly) > 0)")
    else:
        coords, shape = "'[[[\"DOUBLE\"]]]'", (
            f"list_filter(list_transform(c, l -> tile_dedupe(tile_snap(l, {step}))), l -> len(l) >= 2)")
    box = (f"{{'xmin': ST_XMin(m) - {half}, 'ymin': ST_YMin(m) - {half}, "
           f"'xmax': ST_XMax(m) + {half}, 'ymax': ST_YMax(m) + {half}}}")
    if polygons:
        # A speck's pixel: the grid point (cx, cy) its first point snaps to, as the fewest points a
        # ring takes, a triangle over half the pixel there.
        x, y = f"cx * {step}", f"cy * {step}"
        corners = [(x, y), (f"{x} + {step}", y), (f"{x} + {step}", f"{y} + {step}"), (x, y)]
        pixel = "[[[" + ", ".join(f"{{'x': {a}, 'y': {b}}}" for a, b in corners) + "]]]"
        geometry = f"CASE WHEN len(g) > 0 THEN g ELSE {pixel} END"
        box = (f"CASE WHEN len(g) > 0 THEN {box} ELSE {{'xmin': {x}, 'ymin': {y}, "
               f"'xmax': {x} + {step}, 'ymax': {y} + {step}}} END")
        cells = f", round(c[1][1][1][1] / {step}) AS cx, round(c[1][1][1][2] / {step}) AS cy"
        kept = "WHERE len(c) > 0"
    else:
        geometry, cells, kept = "g", "", "WHERE len(g) > 0"
    rows_per_group = _row_group_size(con, table)
    batches = con.execute(
        f"SELECT feature_id{keep}, {geometry} AS geometry, {box} AS bbox FROM ("
        f"SELECT *, {shape} AS g{cells} "
        f"FROM (SELECT *, json_transform(ST_AsGeoJSON(ST_Multi(m))->'coordinates', {coords}) AS c "
        f"FROM (SELECT feature_id{keep}, {mercator} AS m FROM {table}))) "
        f"{kept} ORDER BY feature_id"
    ).to_arrow_reader(rows_per_group)
    kind = "MultiPolygon" if polygons else "MultiLineString"
    geo = json.dumps({"version": GEOPARQUET_VERSION, "primary_column": "geometry", "columns": {
        "geometry": {"encoding": kind.lower(), "geometry_types": [kind],
                     "crs": web_mercator.PROJJSON, "edges": "planar",
                     "covering": {"bbox": {k: ["bbox", k] for k in ("xmin", "ymin", "xmax", "ymax")}}}}})
    schema = batches.schema.with_metadata({"geo": geo, "ugs:lod": str(lod), "ugs:resolution": repr(step)})
    leaf = "geometry" + ".list.element" * (3 if polygons else 2)
    dictionary = [f.name for f in schema if f.name in fields and (
        pa.types.is_string(f.type) or pa.types.is_large_string(f.type) or pa.types.is_integer(f.type))]
    rows = 0
    with pq.ParquetWriter(path, schema, compression="zstd", compression_level=9, write_page_index=True,
                          data_page_size=PAGE_BYTES, max_rows_per_page=PAGE_ROWS, write_batch_size=64,
                          use_dictionary=dictionary, use_byte_stream_split=[f"{leaf}.x", f"{leaf}.y"]) as out:
        for batch in batches:
            out.write_table(pa.Table.from_batches([batch], schema), row_group_size=rows_per_group)
            rows += batch.num_rows
    return rows


def _write_tile_levels(topic: Topic, con: duckdb.DuckDBPyConnection, source: str,
                       written: dict[str, gcs.FileMeta], merge_by: str | None) -> list[str]:
    """Write `{stem}_lod{NN}.parquet` per TILE_LODS from the made-valid `source`, recording each in
    `written`; returns the keys of the levels that failed. A layer that mixes lines and polygons
    gets none: a native GeoArrow column holds one kind."""
    dims = con.execute(f"SELECT min(ST_Dimension(geom)), max(ST_Dimension(geom)) FROM {source} "
                       f"WHERE geom IS NOT NULL").fetchone()
    if dims[0] != dims[1] or dims[0] not in (1, 2):
        print(f"[{topic.fqn}] tile levels: geometry of dimensions {dims}; none written")
        return []
    columns = [c[0] for c in con.execute(f"DESCRIBE {source}").fetchall()]
    fields = _style_fields(topic.stem, columns)
    failed = []
    for lod in TILE_LODS:
        key, path = f"tiles_lod{lod:02d}", config.tile_level_path(topic.stem, lod)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                local = os.path.join(tmp, os.path.basename(path))
                tolerance = lod_resolution(lod) / 111_320  # degrees, as the overviews' are
                table = _overview_table(con, source, tolerance)
                try:
                    if lod <= TILE_MERGE_LOD and merge_by in ("", *columns):
                        _merge(con, table, tolerance, merge_by)
                    rows = _copy_tile_level(con, table, local, lod, fields, dims[0] == 2)
                finally:
                    con.execute(f"DROP TABLE IF EXISTS {table}")
                written[key] = gcs.upload(local, path, content_type=PARQUET_MIME,
                                          cache_control=gcs.CACHE_MUTABLE)
                print(f"[{topic.fqn}] tile level LOD {lod} ({rows:,} features): {config.public_url(path)}")
        except Exception:
            log.exception("[%s] tile level LOD %d FAILED", topic.fqn, lod, extra={"topic": topic.fqn})
            failed.append(key)
    return failed


def write_overviews(topic: Topic, con: duckdb.DuckDBPyConnection, view: str,
                    written: dict[str, gcs.FileMeta], listed: set[str] = frozenset()) -> None:
    """Write `{stem}_overview_{n}.parquet` per OVERVIEW_TOLERANCES when the layer is heavy enough,
    recording each in `written` under its asset key.

    The catalog index refreshes after the run, so a file it lists must outlive the run. This
    removes only the overview files the published item does not list (`listed`); a level this run
    leaves out drops from the item now and from storage on the next run.

    The tile-ready levels (`{stem}_lod{NN}.parquet`, `_write_tile_levels`) are written here too,
    from the same made-valid source, and cleaned up the same way.

    One level at a time. A level that fails is left out and the next is still tried; the call
    raises after the last so the sink reports the failure."""
    paths = [config.overview_path(topic.stem, n) for n in range(1, len(OVERVIEW_TOLERANCES) + 1)]
    base = f"{config.ARCHIVE_PREFIX}/{topic.stem}/{topic.stem}"
    stale = [p for prefix in (f"{base}_overview", f"{base}_lod") for p in gcs.list_paths(prefix)]
    gcs.delete_many([p for p in stale if p not in listed], strict=False)
    vertices, points = con.execute(
        f"SELECT sum(ST_NPoints(geom)), bool_and(ST_GeometryType(geom)::VARCHAR LIKE '%POINT') "
        f"FROM {view}").fetchone()
    if points or (vertices or 0) < OVERVIEW_MIN_VERTICES:
        return
    with _made_valid(topic, con, view) as source:
        previous, failed = written["data"].size, []
        merge_by = _merge_class(topic.stem)
        for n, (tolerance, path) in enumerate(zip(OVERVIEW_TOLERANCES, paths), 1):
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    local = os.path.join(tmp, os.path.basename(path))
                    table = _overview_table(con, source, tolerance)
                    try:
                        # Only the statewide level: at a finer one a click must find the one feature.
                        columns = [c[0] for c in con.execute(f"DESCRIBE {table}").fetchall()]
                        if n == len(OVERVIEW_TOLERANCES) and merge_by in ("", *columns):
                            _merge(con, table, tolerance, merge_by)
                        _copy_geoparquet(con, table, local)
                    finally:
                        con.execute(f"DROP TABLE IF EXISTS {table}")
                    size = os.path.getsize(local)
                    if size >= OVERVIEW_MIN_SHRINK * previous:
                        print(f"[{topic.fqn}] overview {n}: {size:,} B, not under "
                              f"{OVERVIEW_MIN_SHRINK:.0%} of {previous:,} B; skipped")
                        continue
                    written[f"overview_{n}"] = gcs.upload(local, path, content_type=PARQUET_MIME,
                                                          cache_control=gcs.CACHE_MUTABLE)
                    previous = size
                    print(f"[{topic.fqn}] overview {n} ({tolerance} deg): {config.public_url(path)}")
            except Exception:
                log.exception("[%s] overview %d FAILED", topic.fqn, n, extra={"topic": topic.fqn})
                failed.append(n)
        failed += _write_tile_levels(topic, con, source, written, merge_by)
    if failed:
        raise RuntimeError(f"overview and tile levels {failed} failed")


def write_geojson(topic: Topic, con: duckdb.DuckDBPyConnection, view: str,
                  written: dict[str, gcs.FileMeta], listed: bool = False) -> None:
    """Write `{stem}.geojson` when the archive is at most GEOJSON_MAX_BYTES, recording it in
    `written`. A larger layer gets none, and its old file is removed once the published item does
    not list it (`listed`), as write_overviews does."""
    path = config.geojson_path(topic.stem)
    if written["data"].size > GEOJSON_MAX_BYTES:
        if not listed:
            gcs.delete_many([path])
        return
    with tempfile.TemporaryDirectory() as tmp:
        local = os.path.join(tmp, os.path.basename(path))
        con.execute(f"COPY (SELECT * FROM {view}) TO '{local}' (FORMAT GDAL, DRIVER 'GeoJSON', "
                    "LAYER_CREATION_OPTIONS ('RFC7946=YES', 'ID_FIELD=feature_id'))")
        with open(local, "rb") as f:
            written["geojson"] = gcs.put_bytes(f.read(), path, content_type=GEOJSON_MIME,
                                               cache_control=gcs.CACHE_MUTABLE, compress=True)
    print(f"[{topic.fqn}] geojson: {config.public_url(path)}")


def write(topic: Topic, con: duckdb.DuckDBPyConnection, view: str) -> gcs.FileMeta:
    """Write `{stem}.parquet` (latest) + dated archive to GCS. DuckDB streams the COPY (with the
    global hilbert sort) under the memory cap → bounded memory regardless of table size."""
    with tempfile.TemporaryDirectory() as tmp:
        local = os.path.join(tmp, f"{topic.stem}.parquet")
        _copy_geoparquet(con, view, local)
        return _upload(topic, local)
