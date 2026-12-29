"""Rebind ugs-styles → STAC renders, without a full reingest.

A style change (new palette, tweaked spec, published render) doesn't change the data — only how
it's drawn. This re-fetches the ugs-styles manifest and re-runs `attach_renders` over the STAC
items already in GCS, rewriting just the item.json files whose `renders` changed. No DB read, no
transform, no PMTiles — seconds, not minutes. Meant to be triggered by the ugs-styles publish
(after the CDN rsync) so a style edit reaches the viewer hands-free.

    python -m ugs_warehouse.restyle                    # rebind ugs-serving-topics (default scope)
    python -m ugs_warehouse.restyle --collection all   # every collection, incl. pubs
    python -m ugs_warehouse.restyle --refresh          # also rebuild collection.json/items.json
    python -m ugs_warehouse.restyle --dry-run          # report what would change, write nothing
    python -m ugs_warehouse.restyle --workers 16       # cap parallelism (default 32)

A publication layer with no ugs-styles style binds the style file the vectors job generated for it
(`ugs:generated_style`); an ugs-styles style for the same id wins. A single-file publication carries
its layer on the Collection, so the Collection is rebound too.

Renders live on the item.json (what the viewer reads for a layer's style_url), so a refresh of
the items.json index isn't required for styling to take effect — it's offered only to keep the
index's asset summaries exact (the `style` asset chip).
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from .core import cdn, config, gcs, jobs, stac, styles


def _clear_renders(item: dict) -> bool:
    """Strip any existing render binding so a re-attach is authoritative (a removed style must
    drop out, not linger). Returns True if the item (or Collection) had a render binding."""
    props = stac.doc_fields(item)
    had = "ugs:renders" in props or "renders" in props  # "renders" = pre-rename items, also strip
    props.pop("ugs:renders", None)
    props.pop("renders", None)
    # Drop any legacy STAC render-extension declaration (we no longer use it — see attach_renders).
    legacy_render = "stac-extensions.github.io/render/"
    exts = [e for e in (item.get("stac_extensions") or []) if legacy_render not in e]
    if exts:
        item["stac_extensions"] = exts
    else:
        item.pop("stac_extensions", None)
    # attach_renders adds the default render's GL fragment as a `style`-keyed asset.
    (item.get("assets") or {}).pop("style", None)
    return had


def _scope_paths(collection: str) -> list[str]:
    """Every object path in the requested scope: only the collection's sub-prefix (not the whole
    catalog) so a 25-item serving-topics rebind doesn't enumerate ~7k pub items first. `all` lists
    everything."""
    list_prefix = (
        config.STAC_PREFIX if collection == "all" else f"{config.STAC_PREFIX}/{collection}/"
    )
    return gcs.list_paths(list_prefix)


def _scoped_groups(collection: str, paths: list[str] | None = None) -> dict[str, list[str]]:
    """{collection_path: [item_id]} for the requested scope, from `paths` (one `_scope_paths`
    listing) or a fresh listing."""
    groups = stac._group_items(_scope_paths(collection) if paths is None else paths)
    if collection != "all":
        groups = {
            cp: iids
            for cp, iids in groups.items()
            if cp == collection or cp.startswith(collection + "/")
        }
    return groups


def _single_file_collections(collection: str, groups: dict[str, list[str]],
                             paths: list[str]) -> list[str]:
    """Publication Collection paths (`<group>/<SERIES>/<SID>`) among `paths` (the scope's listing)
    that hold no Items. A single-file publication carries its one layer on its Collection, so its
    style binds there. Collections with Items (`groups`) are skipped, and so is every collection
    outside the publication groups (a serving-topic layer's, for one)."""
    out = []
    for path in paths:
        rel = path[len(config.STAC_PREFIX):].lstrip("/")
        layout = stac.pub_layout_of(rel)
        if not layout or not layout[2] or layout[3] != "collection.json":
            continue
        coll_path = "/".join(layout[:3])
        if coll_path not in groups and (collection == "all" or coll_path == collection
                                        or coll_path.startswith(collection + "/")):
            out.append(coll_path)
    return out


def report(*, collection: str = "ugs-serving-topics") -> int:
    """Diagnose binding: for every item in scope say matched / id-miss / asset-miss, and list
    manifest styles that matched no item in scope. Read-only — writes nothing. Use this when
    'some styles refresh but not all': it shows exactly which item ids or asset keys don't line up.
    """
    styles.refresh()  # authoritative re-read; a cached manifest would report stale bindings
    manifest = styles._manifest()
    man_ids = {styles._entry_key(e) for e in manifest}
    man_assets: dict[str, set[str]] = {}
    for e in manifest:
        default = ["cog"] if str(e.get("kind") or "vector") == "raster" else ["pmtiles"]
        man_assets.setdefault(styles._entry_key(e), set()).update(e.get("assets") or default)
    print(f"[report] manifest: {len(manifest)} entries, {len(man_ids)} distinct item ids")

    groups = _scoped_groups(collection)
    matched, asset_miss, no_style, scope_ids = [], [], [], set()
    for coll_path, iids in groups.items():
        for iid in sorted(iids):
            scope_ids.add(iid)
            try:
                item = json.loads(gcs.get_bytes(stac.item_object_path(coll_path, iid)).decode())
            except Exception:  # noqa: BLE001
                continue
            keys = set((item.get("assets") or {}).keys())
            renders, _ = stac.renders_for_item(item, keys, coll_path=coll_path)
            plate_base = stac.plate_base_id(item)
            raster_layer = stac.raster_layer_id(item, coll_path=coll_path)
            # A plate may bind under its pub's id and a dated raster under its collection/layer id.
            for alias in (plate_base, raster_layer):
                if alias is not None and alias in man_ids:
                    scope_ids.add(alias)
            style_id = next((k for k in (iid, plate_base, raster_layer) if k is not None and k in man_ids), None)
            if renders:
                matched.append(iid)
            elif style_id:
                asset_miss.append((iid, sorted(man_assets.get(style_id, set())), sorted(keys)))
            else:
                no_style.append(iid)

    orphans = sorted(man_ids - scope_ids)
    _print_report(collection, scope_ids, matched, asset_miss, no_style, orphans)
    return len(asset_miss) + len(orphans)


def _print_report(collection, scope_ids, matched, asset_miss, no_style, orphans) -> None:
    """Print the report's scope summary and its asset-miss, orphan and no-style lists."""
    print(f"[report] in scope '{collection}': {len(scope_ids)} items — "
          f"{len(matched)} styled, {len(asset_miss)} asset-miss, {len(no_style)} no manifest entry")
    if asset_miss:
        print("  ASSET-MISS (id matches a style, but the targeted asset key isn't on the item):")
        for iid, want, have in asset_miss:
            print(f"    {iid}: style wants assets {want}, item has asset keys {have}")
    if orphans:
        print(f"  ORPHAN styles ({len(orphans)}) — manifest item ids with no matching item in scope "
              "(wrong/renamed id, or item lives in another collection):")
        for iid in orphans:
            print(f"    {iid}")
    if no_style:
        print(f"  no manifest entry ({len(no_style)}): {', '.join(no_style)}")


def restyle(*, collection: str = "ugs-serving-topics", refresh: bool = False,
            dry_run: bool = False, workers: int = 32) -> int:
    paths = _scope_paths(collection)
    groups = _scoped_groups(collection, paths)
    # refresh, not warm: this job is triggered seconds after a style publish, so it must re-read
    # the manifest rather than trust anything already cached in-process.
    n_entries = styles.refresh()
    print(f"[restyle] styles manifest: {n_entries} entries")

    tasks: list[tuple[str, str | None]] = []
    for coll_path, item_ids in groups.items():
        for iid in sorted(item_ids):
            tasks.append((coll_path, iid))
    # iid None = the Collection itself, for a single-file publication.
    tasks += [(cp, None) for cp in sorted(_single_file_collections(collection, groups, paths))]

    failures: list[str] = []  # list.append is atomic, so the pool's threads share it

    def process_task(task: tuple[str, str | None]) -> bool:
        coll_path, iid = task
        obj = (stac.item_object_path(coll_path, iid) if iid
               else stac.collection_object_path(coll_path))
        try:
            item = json.loads(gcs.get_bytes(obj).decode())
        except Exception as e:  # noqa: BLE001 — recorded and raised after the pool, so the rest still rebind
            failures.append(f"{obj}: {type(e).__name__}: {e}")
            return False
        had = _clear_renders(item)
        item["_collection_path"] = coll_path  # lets attach_renders verify ugs-rasters/ scope
        stac.attach_renders(item)  # re-match against the fresh manifest
        now = "ugs:renders" in stac.doc_fields(item)
        if not had and not now:
            return False  # never styled (e.g. a pub COG plate) — leave it untouched
        if dry_run:
            print(f"  {'~' if had else '+'} {coll_path}/{iid or ''}"
                  + ("" if now else "  (style removed)"))
            return True
        if iid:
            stac.write_item(item)
        else:
            item.pop("_collection_path", None)
            stac.update_collection(item, coll_path)
        print(f"  {'~' if had else '+'} {config.public_url(obj)}")
        return True

    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(process_task, tasks))
    changed = sum(1 for r in results if r)

    rebound_topics = [iid for (cp, iid), r in zip(tasks, results, strict=True)
                      if r and iid and cp.split("/")[0] == stac.SERVING_TOPICS_CATALOG]
    if rebound_topics and not dry_run and not config.IS_REVIEW_CATALOG:
        # A style change is a preview change. Every styled topic item in scope is rewritten, so in
        # practice a topic restyle always starts a run; its content-hash skip re-renders only what the
        # new styles affect. Started for all topics, not the rebound ids: an id list runs as a single
        # task (core/jobs.py), and here it would name nearly every topic. Skipped for the review
        # catalog, which has no topic-thumbs Cloud Run job.
        jobs.start_topic_thumbs()
    refresh, cdn_error = (False, None) if dry_run else _publish(rebound_topics, refresh)
    print(f"[restyle] {'would rebind' if dry_run else 'rebound'} {changed} item(s)"
          + ("" if refresh or dry_run else " (run --refresh to refresh items.json asset summaries)"))
    _raise_on_read_failures(failures)
    if not dry_run and (drifted := _verify(groups)):
        # A run that wrote stale renders must not exit 0; see _verify.
        raise RuntimeError(f"restyle wrote {len(drifted)} render(s) that don't match the manifest")
    if cdn_error:
        raise RuntimeError("restyle could not invalidate the CDN") from cdn_error
    return changed


def _publish(rebound_topics: list[str], refresh: bool) -> tuple[bool, Exception | None]:
    """Refresh the catalog when asked or when invalidating, then invalidate the pending topics.

    The FeatureServer draws each render from its Esri JSON, which a publish can change in place, and
    reads the bindings from items.json, so an invalidation needs the refresh first. Returns whether
    it refreshed, and a CDN failure for the caller to raise after its checks."""
    invalidating = bool(rebound_topics) and cdn.enabled()
    error = _cdn_step(lambda: cdn.mark(rebound_topics)) if invalidating else None
    if not (refresh or invalidating):
        return False, error
    problems = stac.refresh_catalog()
    return True, _cdn_step(lambda: cdn.flush(problems)) or error


def _cdn_step(fn) -> Exception | None:
    """Run a CDN step; its failure is returned for the caller to raise after its checks."""
    try:
        fn()
        return None
    except Exception as e:  # noqa: BLE001
        return e


def _raise_on_read_failures(failures: list[str]) -> None:
    """List every object the pool could not read on stderr, then raise if there were any."""
    if not failures:
        return
    print(f"[restyle] FAILED to read {len(failures)} object(s):", file=sys.stderr)
    for f in sorted(failures):
        print(f"    {f}", file=sys.stderr)
    raise RuntimeError(f"restyle could not read {len(failures)} object(s); first: {sorted(failures)[0]}")


_RASTER_VERIFY_KEYS = ("colormap_name", "colormap", "rescale", "nodata", "legend")


def _expected_verify_keys(want: dict) -> list[str]:
    """Fields `_render_block` actually writes for `want` (vector omits falsy legend; raster uses `is not None`)."""
    if str(want.get("kind") or "vector") == "raster":
        return [k for k in _RASTER_VERIFY_KEYS if want.get(k) is not None]
    return ["legend"] if want.get("legend") else []


def _verify(groups: dict[str, list[str]]) -> list[str]:
    """Re-read what we just wrote and diff each item's legend and raster render fields against the
    manifest.

    The original failure mode was silent: the job bound a stale manifest, wrote it onto every item,
    and exited 0 — so the publish workflow went green while the catalog served old colors. Reading
    the items back turns that into a visible failure instead of a quiet one.
    """
    manifest = {styles._entry_key(e): e for e in styles._manifest()}
    drifted: list[str] = []
    for coll_path, item_ids in groups.items():
        is_raster_coll = coll_path.startswith(f"{stac.RASTER_CATALOG}/")
        coll_leaf = coll_path.rsplit("/", 1)[-1] if is_raster_coll else ""
        for iid in sorted(item_ids):
            # Short-circuit before any GCS GET when neither the item nor its raster layer has a manifest entry.
            candidate = manifest.get(iid) or (manifest.get(coll_leaf) if coll_leaf else None)
            if not candidate or not _expected_verify_keys(candidate):
                continue
            try:
                item = json.loads(gcs.get_bytes(stac.item_object_path(coll_path, iid)).decode())
            except Exception:  # noqa: BLE001 — an unreadable item isn't a drift signal
                continue
            raster_layer = stac.raster_layer_id(item, coll_path=coll_path)
            want = manifest.get(iid) or (manifest.get(raster_layer) if raster_layer else None)
            if not want:
                continue
            checked_keys = _expected_verify_keys(want)
            if not checked_keys:
                continue
            render_id = str(want.get("render") or "default")
            got = ((item.get("properties") or {}).get("ugs:renders") or {}).get(render_id)
            if got and any(got.get(k) != want.get(k) for k in checked_keys):
                drifted.append(f"{coll_path}/{iid}")
    if drifted:
        print(f"[restyle] DRIFT — {len(drifted)} item(s) don't match the manifest after writing:")
        for d in drifted:
            print(f"    {d}")
    return drifted


def main() -> int:
    ap = argparse.ArgumentParser(description="Rebind ugs-styles renders into STAC (no reingest)")
    ap.add_argument("--collection", default="ugs-serving-topics",
                    help="limit restyle to a specific collection (default: ugs-serving-topics; use 'all' for everything)")
    ap.add_argument("--refresh", action="store_true",
                    help="also rebuild collection.json + items.json (keeps index asset summaries exact)")
    ap.add_argument("--dry-run", action="store_true", help="report changes, write nothing")
    ap.add_argument("--report", action="store_true",
                    help="diagnose binding (matched / id-miss / asset-miss + orphan styles); writes nothing")
    ap.add_argument("--workers", type=int, default=32,
                    help="number of parallel threads for GCS operations (default: 32)")
    args = ap.parse_args()
    if args.report:
        report(collection=args.collection)
        return 0
    restyle(collection=args.collection, refresh=args.refresh, dry_run=args.dry_run, workers=args.workers)
    return 0


if __name__ == "__main__":
    sys.exit(main())
