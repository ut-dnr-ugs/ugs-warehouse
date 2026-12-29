"""The archive sink writes generalized overview levels for heavy line/polygon layers, and only them."""
from __future__ import annotations

from pathlib import Path

import pyarrow.parquet as pq
import pytest

from ugs_warehouse.core import gcs, stac
from ugs_warehouse.vector import sink_archive, sink_stac
from ugs_warehouse.vector.topics import Topic

duckdb = pytest.importorskip("duckdb")

TOPIC = Topic("wetlands_nonriverine_current", "wetlands")
PATHS = [sink_archive.config.overview_path(TOPIC.stem, n) for n in (1, 2, 3)]
LEGACY = f"{sink_archive.config.ARCHIVE_PREFIX}/{TOPIC.stem}/{TOPIC.stem}_overview.parquet"
# 200 detailed circles 0.2 deg across, then a dense field of 0.0001 deg specks, all in one 0.001 cell.
HEAVY = ("SELECT i + 1 AS feature_id, 'w' || i AS name, CASE WHEN i < 200 "
         "THEN ST_Buffer(ST_Point(i, 0), 0.2, 500) "
         "ELSE ST_Buffer(ST_Point(300.0002 + (i % 3) * 0.0002, 0.0002), 0.00005, 2) END AS geom "
         "FROM range(209) r(i)")


@pytest.fixture
def uploads(monkeypatch, tmp_path):
    calls = {"upload": {}, "delete": [], "stored": [LEGACY, *PATHS]}

    def upload(local, path, **_):
        kept = tmp_path / path.replace("/", "_")
        kept.write_bytes(Path(local).read_bytes())
        calls["upload"][path] = str(kept)
        return gcs.FileMeta(kept.stat().st_size)

    monkeypatch.setattr(sink_archive.gcs, "upload", upload)
    monkeypatch.setattr(sink_archive.gcs, "list_paths", lambda prefix: calls["stored"])
    monkeypatch.setattr(sink_archive.gcs, "delete_many",
                        lambda paths, **_: calls["delete"].extend(paths))
    monkeypatch.setattr(sink_archive, "OVERVIEW_MIN_VERTICES", 1)
    monkeypatch.setattr(sink_archive, "OVERVIEW_TOLERANCES", (0.001, 0.01, 0.1))
    monkeypatch.setattr(sink_archive, "_merge_class", lambda item_id: None)
    return calls


def _con(sql: str):
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")
    con.execute(f"CREATE VIEW v AS {sql}")
    return con


def _write(sql: str = HEAVY, archive_size: int = 10**9, listed: set[str] = frozenset()) -> dict:
    written = {"data": gcs.FileMeta(archive_size)}
    sink_archive.write_overviews(TOPIC, _con(sql), "v", written, listed)
    return written


def test_each_tolerance_is_at_most_a_pixel_at_its_zoom():
    """The server reads a level only when the request's offset, a pixel in degrees, is at least it."""
    for tolerance, lod in zip(sink_archive.OVERVIEW_TOLERANCES, (11, 9, 7)):
        assert 0.9 * 360 / (256 * 2**lod) < tolerance <= 360 / (256 * 2**lod)


def test_levels_keep_features_in_order_and_thin_specks_to_one_per_cell(uploads):
    written = _write()
    assert set(written) == {"data", "overview_1", "overview_2", "overview_3"}
    assert list(uploads["upload"]) == PATHS
    level = pq.read_table(uploads["upload"][PATHS[0]], columns=["feature_id", "name"])
    ids = level.column("feature_id").to_pylist()
    # every large feature with its attributes, and one of the nine specks
    assert ids[:200] == list(range(1, 201)) and len(ids) == 201 and ids[200] > 200
    assert level.column("name").to_pylist()[:200] == [f"w{i}" for i in range(200)]
    assert LEGACY in uploads["delete"]


def _rows(local: str) -> list[tuple]:
    return _con("SELECT 1").execute(
        f"SELECT feature_id, name, ST_Area(geom) FROM '{local}' ORDER BY feature_id").fetchall()


def test_the_statewide_level_merges_each_block_of_one_class(uploads, monkeypatch):
    monkeypatch.setattr(sink_archive, "_merge_class", lambda item_id: "")
    _write()
    finer, merged = _rows(uploads["upload"][PATHS[1]]), _rows(uploads["upload"][PATHS[2]])
    assert 0 < len(merged) < len(finer) / 2 and len(finer) == 201
    # each merged shape keeps one feature's own attributes, and every shape drawn is still there
    assert all(name == f"w{fid - 1}" for fid, name, _ in merged if fid <= 200)
    assert sum(a for *_, a in merged) == pytest.approx(sum(a for *_, a in _rows(
        _write_level_unmerged(monkeypatch, uploads))), rel=1e-6)


def _write_level_unmerged(monkeypatch, uploads) -> str:
    monkeypatch.setattr(sink_archive, "_merge_class", lambda item_id: None)
    _write()
    return uploads["upload"][PATHS[2]]


def test_the_statewide_level_keeps_features_of_different_classes_apart(uploads, monkeypatch):
    monkeypatch.setattr(sink_archive, "_merge_class", lambda item_id: "name")   # every name differs
    _write()
    assert len(_rows(uploads["upload"][PATHS[2]])) == 201


def test_a_style_field_the_layer_lacks_leaves_the_level_unmerged(uploads, monkeypatch):
    monkeypatch.setattr(sink_archive, "_merge_class", lambda item_id: 'no "such" field')
    _write()
    assert len(_rows(uploads["upload"][PATHS[2]])) == 201


@pytest.mark.parametrize(("render", "want"), [
    ({"field": "wetland_type", "legend": [{}, {}]}, "wetland_type"),
    ({"legend": [{}]}, ""),
    ({"legend": [{}, {}]}, None),   # classes the style tells apart by a filter: left unmerged
])
def test_merge_class_comes_from_the_style(monkeypatch, render, want):
    monkeypatch.setattr(sink_archive.styles, "renders_for", lambda item_id, keys: ({"default": render}, None))
    assert sink_archive._merge_class("x") == want


def test_each_level_is_smaller_than_the_last(uploads):
    written = _write()
    sizes = [written[f"overview_{n}"].size for n in (1, 2, 3)]
    assert sizes == sorted(sizes, reverse=True) and sizes[0] < 10**9


def test_a_level_not_much_smaller_than_the_last_is_skipped(uploads, monkeypatch):
    monkeypatch.setattr(sink_archive, "OVERVIEW_TOLERANCES", (0.001, 0.00101, 0.1))
    written = _write()
    assert set(written) == {"data", "overview_1", "overview_3"}
    assert PATHS[1] not in uploads["upload"]


def test_a_layer_of_only_specks_keeps_some(uploads):
    _write("SELECT i + 1 AS feature_id, ST_Buffer(ST_Point(i * 0.5, 0), 0.00005, 2) AS geom FROM range(4) r(i)")
    assert uploads["upload"]
    for local in uploads["upload"].values():
        assert pq.read_metadata(local).num_rows == 4   # one per cell


def test_a_channel_narrower_than_the_tolerance_keeps_its_bends(uploads):
    """At the full tolerance its two banks fold into one straight dash."""
    zigzag = "ST_GeomFromText('LINESTRING(0 0, 0.01 0.0006, 0.02 0, 0.03 0.0006, 0.04 0)')"
    _write(f"SELECT 1 AS feature_id, ST_Buffer({zigzag}, 0.00002) AS geom")
    level = uploads["upload"][PATHS[0]]
    bends = _con("SELECT 1").execute(f"SELECT ST_NPoints(geom) FROM '{level}'").fetchone()[0]
    assert bends >= 8   # its bends; the full tolerance leaves a 4-point dash


def test_points_and_light_layers_write_no_overviews(uploads, monkeypatch):
    monkeypatch.setattr(sink_archive, "OVERVIEW_MIN_VERTICES", 10**6)
    for sql in ("SELECT 1 AS feature_id, ST_Point(0, 0) AS geom",
                "SELECT 1 AS feature_id, ST_Buffer(ST_Point(0, 0), 1) AS geom"):
        assert set(_write(sql)) == {"data"}
    assert not uploads["upload"]


def test_only_files_the_published_item_does_not_list_are_removed(uploads):
    """The catalog index refreshes after the run, so a file it lists must still be there."""
    _write(listed={PATHS[0], PATHS[2]})
    assert uploads["delete"] == [LEGACY, PATHS[1]]


def test_a_failed_level_leaves_the_others_and_is_not_listed(uploads, monkeypatch):
    """The old file is of the old archive, so the item must not go on listing it."""
    real = sink_archive.gcs.upload

    def flaky(local, path, **kw):
        if path == PATHS[1]:
            raise OSError("upload failed")
        return real(local, path, **kw)

    monkeypatch.setattr(sink_archive.gcs, "upload", flaky)
    written = {"data": gcs.FileMeta(10**9)}
    with pytest.raises(RuntimeError, match=r"\[2\]"):
        sink_archive.write_overviews(TOPIC, _con(HEAVY), "v", written)
    assert set(written) == {"data", "overview_1", "overview_3"}


def _overview_assets(monkeypatch, file_meta: dict, published: dict, present: set[str]) -> dict:
    monkeypatch.setattr(sink_stac.gcs, "exists", lambda p: p in present)
    monkeypatch.setattr(sink_stac, "_table_columns", lambda c, v: [])
    monkeypatch.setattr(sink_stac.stac, "prior_file_fields", lambda cp, iid: published)
    assets = sink_stac._assets(TOPIC, None, "v", "x.pmtiles", {}, file_meta)
    return {k: a for k, a in assets.items() if k.startswith("overview")}


def test_a_rewritten_archive_lists_only_the_levels_written_with_it(monkeypatch):
    """A level left out stays in storage until the next run, but the item stops listing it."""
    written = {"data": gcs.FileMeta(9), "overview_1": gcs.FileMeta(5), "overview_3": gcs.FileMeta(2)}
    assets = _overview_assets(monkeypatch, written, {"overview_2": {"file:size": 4}}, set(PATHS))
    assert set(assets) == {"overview_1", "overview_3"}


def test_an_unchanged_archive_keeps_the_published_levels(monkeypatch):
    published = {"overview_1": {"file:size": 5}, "overview_2": {"file:size": 4}}
    assets = _overview_assets(monkeypatch, {}, published, {PATHS[0], PATHS[2]})
    assert set(assets) == {"overview_1"}
    assert sink_stac.published_overviews(TOPIC) == {PATHS[0], PATHS[1]}


def test_stac_lists_each_level_with_its_role_and_tolerance(monkeypatch):
    monkeypatch.setattr(sink_stac.gcs, "exists", lambda p: True)
    monkeypatch.setattr(sink_stac, "_table_columns", lambda c, v: [])
    monkeypatch.setattr(sink_stac.stac, "prior_file_fields", lambda cp, iid: {})
    written = {"data": gcs.FileMeta(9), "overview_1": gcs.FileMeta(5), "overview_3": gcs.FileMeta(2)}
    assets = sink_stac._assets(TOPIC, None, "v", "x.pmtiles", {}, written)
    tols = sink_archive.OVERVIEW_TOLERANCES
    assert {k: (a["roles"], a["ugs:simplify_tolerance"]) for k, a in assets.items() if k.startswith("overview")} \
        == {"overview_1": (["ugs:overview"], tols[0]), "overview_3": (["ugs:overview"], tols[2])}
    assert assets["overview_1"]["file:size"] == 5
    index = stac._index_entry({"id": "x", "assets": assets})["assets"]
    assert index["overview_3"]["ugs:simplify_tolerance"] == tols[2]
    assert index["overview_3"]["roles"] == ["ugs:overview"]


# Two bow-ties (self-intersecting rings) and a null among the circles: ST_Union_Agg cannot merge invalid
# polygons, and before ST_MakeValid every hazards topic lost its statewide level, then all of them.
INVALID = ("SELECT i + 1 AS feature_id, 'w' AS name, CASE WHEN i = 2 THEN NULL WHEN i < 2 "
           "THEN ST_GeomFromText('POLYGON((' || i || ' 0, ' || (i + 1) || ' 1, ' || (i + 1) || ' 0, ' "
           "|| i || ' 1, ' || i || ' 0))') ELSE ST_Buffer(ST_Point(i * 0.3, 0), 0.2, 500) END AS geom "
           "FROM range(60) r(i)")


def test_invalid_polygons_still_get_every_level(uploads, monkeypatch):
    monkeypatch.setattr(sink_archive, "_merge_class", lambda item_id: "")  # merge, as prod does
    monkeypatch.setattr(sink_archive, "OVERVIEW_MIN_SHRINK", 2)  # a small layer: keep every level
    written = _write(INVALID)
    assert [k for k in written if k.startswith("overview")] == ["overview_1", "overview_2", "overview_3"]
    for path in PATHS:
        con = duckdb.connect()
        con.execute("INSTALL spatial; LOAD spatial;")
        kinds = con.execute(f"SELECT DISTINCT ST_GeometryType(geom)::VARCHAR "
                            f"FROM '{uploads['upload'][path]}'").fetchall()
        assert {k for (k,) in kinds} <= {"POLYGON", "MULTIPOLYGON"}, kinds


def test_overview_table_repairs_invalid_source_geometry():
    """Bow-ties fed straight in, bypassing `_made_valid()` (the source-level repair `write_overviews`
    normally runs first): `_overview_table()` must still hand back valid geometry on its own, since
    `ST_SimplifyPreserveTopology` has a known GEOS edge case that can leave a shape invalid."""
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")
    con.execute(
        "CREATE VIEW v AS SELECT i + 1 AS feature_id, 'w' AS name, ST_GeomFromText("
        "'POLYGON((' || i || ' 0, ' || (i + 1) || ' 1, ' || (i + 1) || ' 0, ' "
        "|| i || ' 1, ' || i || ' 0))') AS geom FROM range(5) r(i)")
    assert con.execute("SELECT count(*) FROM v WHERE NOT ST_IsValid(geom)").fetchone()[0] == 5
    table = sink_archive._overview_table(con, "v", 1.0)
    kinds = con.execute(f"SELECT DISTINCT ST_GeometryType(geom)::VARCHAR, ST_IsValid(geom) "
                        f"FROM {table}").fetchall()
    assert kinds == [("MULTIPOLYGON", True)]


def test_merge_tolerates_invalid_geometry():
    """`_merge()` is belt-and-suspenders: `_overview_table()` validates its own output before
    `_merge()` ever runs, but `ST_Union_Agg` still raises `TopologyException` on invalid input, so
    `_merge()` repairs what it is handed rather than assume its one caller already did."""
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")
    # Five self-intersecting "bow-tie" rings, confirmed to make ST_Union_Agg raise
    # ("TopologyException: side location conflict") when fed in unvalidated.
    con.execute(
        "CREATE TABLE t AS SELECT i + 1 AS feature_id, 'w' AS name, ST_GeomFromText("
        "'POLYGON((' || i || ' 0, ' || (i + 1) || ' 1, ' || (i + 1) || ' 0, ' "
        "|| i || ' 1, ' || i || ' 0))') AS geom FROM range(5) r(i)")
    assert con.execute("SELECT count(*) FROM t WHERE NOT ST_IsValid(geom)").fetchone()[0] == 5
    sink_archive._merge(con, "t", 1.0, "")  # one merge block: MERGE_BLOCK_PX=32 * tolerance=1.0
    kind, valid = con.execute(
        "SELECT ST_GeometryType(geom)::VARCHAR, ST_IsValid(geom) FROM t").fetchone()
    assert valid is True
    assert kind in ("POLYGON", "MULTIPOLYGON")


def test_the_repairs_are_dropped_after_the_levels(uploads):
    """Cloud Run's /tmp is RAM: nothing of the repair outlives write_overviews."""
    con = _con(INVALID)
    sink_archive.write_overviews(TOPIC, con, "v", {"data": gcs.FileMeta(10**9)})
    left = con.execute("SELECT table_name FROM duckdb_tables() WHERE table_name LIKE 'v\\_%' ESCAPE '\\' "
                       "UNION ALL SELECT view_name FROM duckdb_views() WHERE view_name LIKE 'v\\_%' "
                       "ESCAPE '\\'").fetchall()
    assert left == [], left


def test_write_summary_skips_small_layers(monkeypatch, uploads):
    con = duckdb.connect()
    con.execute("CREATE TABLE v AS SELECT 1 AS id, 'a' AS name")
    written = {"data": gcs.FileMeta(100)}  # under 5 MB
    sink_archive.write_summary(TOPIC, con, "v", written)
    assert "summary" not in written


def test_write_summary_exports_aspatial_parquet(monkeypatch, uploads):
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")
    con.execute("CREATE TABLE v AS SELECT 1 AS id, 'a' AS name, ST_Point(0, 0) AS geom")
    written = {"data": gcs.FileMeta(10**7)}  # 10 MB
    sink_archive.write_summary(TOPIC, con, "v", written)
    assert "summary" in written
    path = sink_archive.config.summary_path(TOPIC.stem)
    uploaded = uploads["upload"][path]
    summary_cols = [c[0] for c in duckdb.connect().execute(f"DESCRIBE SELECT * FROM read_parquet('{uploaded}')").fetchall()]
    assert "geom" not in summary_cols
    assert "id" in summary_cols
    assert "name" in summary_cols
