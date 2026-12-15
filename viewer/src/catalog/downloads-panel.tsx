// Export: the GeoParquet converted to another format in the browser. The published files themselves
// are the Assets panel, in `endpoints-panel.tsx`.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { useCallback, useRef, useState, useSyncExternalStore } from "react";

import { currentExports, holdsOneGeomType, subscribeExport } from "@/data/download";
import { type ExportFormat, exportFormatsFor } from "@/data/export-formats";
import { parquetAsset, type StacDoc } from "@/stac";
import { C } from "@/ui/ui";
import { UiSelect } from "@/ui/select";

import { Panel } from "./panel";
import { exportFindings, type Finding, findingsHeading } from "./export-findings";
import { isSpatialData } from "./item-view";
import { to2d, toBbox } from "@/lib/bbox";
import { useReadViewBounds } from "@/map/preview-map";
import { qk } from "@/query-keys";

const EPSG_ITEMS = [
  { value: "4326", label: "WGS 84 (EPSG:4326)" },
  { value: "26912", label: "NAD83 / UTM 12N (EPSG:26912)" },
  { value: "32612", label: "WGS84 / UTM 12N (EPSG:32612)" },
  { value: "3857", label: "Web Mercator (EPSG:3857)" },
  { value: "other", label: "Other (any EPSG)…" },
];

// Formats that pull gdal3.js (~40 MB) on first use, versus DuckDB's few MB.
const GDAL_FORMATS = new Set<ExportFormat>(["shp", "gpkg", "gdb", "fgb"]);

// One row per format, the name and its hint on one line, so the list stays short.
const ROW = "flex w-full items-baseline justify-between gap-3 px-3 py-2 text-left text-sm text-foreground " +
  "no-underline hover:bg-muted hover:text-primary aria-disabled:cursor-not-allowed aria-disabled:opacity-50";
const ROW_SUB = "ml-2 text-xs font-normal text-muted-foreground";
const BBOX_LABELS = ["W", "S", "E", "N"];
const PRESET_EPSG = new Set(EPSG_ITEMS.map((e) => Number(e.value)).filter(Number.isFinite));
type Box = [number, number, number, number];

/** A number field that keeps its own text while you type and commits on blur or Enter. An invalid
 *  value reverts, so a half-typed number never reaches the URL. */
function CommitNumber({ value, onCommit, valid, ...rest }: {
  value: number; onCommit: (v: number) => void; valid: (v: number) => boolean;
} & Omit<React.InputHTMLAttributes<HTMLInputElement>, "value" | "defaultValue" | "onBlur" | "onKeyDown">) {
  const commit = (el: HTMLInputElement) => {
    const v = Number(el.value);
    if (el.value.trim() !== "" && Number.isFinite(v) && valid(v)) { if (v !== value) onCommit(v); }
    else el.value = String(value);
  };
  // A new value from outside (reset, map view, back/forward, a reordered edge) replaces the text in
  // place: remounting would drop focus. `data-v` is the last value applied, so typing survives
  // unrelated renders.
  const sync = (el: HTMLInputElement | null) => {
    if (el && el.dataset.v !== String(value)) { el.value = String(value); el.dataset.v = String(value); }
  };
  return (
    <input ref={sync} type="number" defaultValue={value} {...rest}
      onBlur={(e) => commit(e.currentTarget)}
      onKeyDown={(e) => { if (e.key === "Enter") commit(e.currentTarget); }} />
  );
}

// Carries its own format, so rendering it never reaches back into the mutation's variables.
type Warning = { fmt: ExportFormat; findings: Finding[] };

export function DownloadsPanel({ item }: { item: StacDoc }) {
  const parquet = parquetAsset(item);
  const fullBbox = to2d(item.bbox);
  // The CRS and clip live in the URL, so a reload or a shared link keeps them (nav.ts drops them
  // when the item changes).
  const { crs, clip } = useSearch({ from: "__root__", select: (s) => ({ crs: s.crs, clip: s.clip }) });
  const navigate = useNavigate();
  const setExport = (next: { crs?: number; clip?: Box }) =>
    navigate({ to: ".", replace: true, search: (prev) => ({ ...prev, ...next, ...("clip" in next ? { clip: toBbox(next.clip) } : {}) }) });
  const epsg = crs ?? 4326;
  // Only the moment between picking "Other" and typing a code is not in the URL.
  const [pickedOther, setPickedOther] = useState(false);
  const customEpsg = pickedOther || !PRESET_EPSG.has(epsg);
  const readViewBounds = useReadViewBounds();
  const queryClient = useQueryClient();

  // The export outlives this component: the panel is keyed per item, so switching items remounts
  // it while the run continues. Reading the module's own state keeps the indicator and Cancel on
  // screen wherever the user ends up.
  const running = useSyncExternalStore(subscribeExport, currentExports);
  const invoker = useRef<HTMLButtonElement | null>(null);
  const ticket = useRef<number | null>(null);

  const run = useMutation({
    mutationFn: async ({ fmt, force }: { fmt: ExportFormat; force?: boolean }): Promise<Warning | undefined> => {
      const { beginExport, endRun, exportItem, exportWarnings, startRun } = await import("@/data/download");
      // The ticket is taken BEFORE the pre-flight, which is the slow part — a cancel during it
      // has to suppress the delivery too.
      const epoch = ticket.current = beginExport();
      // Track it from here, not from exportItem: the pre-flight is the long phase, and a panel
      // remounted during it would otherwise show no indicator and no way to cancel.
      startRun({ id: epoch, stem: String(item.id ?? "export"), fmt });
      // Every format reads the whole GeoParquet into the tab, so every format is pre-flighted.
      // A failed pre-flight just proceeds to the export.
      if (!force) {
        const w = await queryClient.fetchQuery({
          queryKey: qk.exportPreflight(parquet!.href, fmt, clip),
          queryFn: () => exportWarnings(parquet!.href, fmt, clip),
          staleTime: Infinity,   // the file and the clip are in the key, so the answer cannot go stale
        })
          .catch((e) => { console.warn("export pre-flight failed", e); return null; });
        const found = w ? exportFindings(w, fmt) : [];
        if (found.length) { endRun(epoch); return { fmt, findings: found }; }   // no export follows, so release the ticket
      }
      await exportItem(parquet!.href, String(item.id ?? "export"), fmt, clip, epsg, epoch);
    },
  });
  const busy = run.isPending ? run.variables.fmt : null;
  // Suppresses the delivery, not the work: see cancelExports.
  // Cancels one run by id — never everything in flight.
  const cancelRun = (id: number) => {
    void import("@/data/download").then((m) => m.cancelExport(id));
    if (id === ticket.current) { ticket.current = null; run.reset(); }
  };
  // Stable identity: an inline arrow is a new ref every commit, so React would re-run it on each
  // render and steal focus back from the clip and CRS inputs the warning tells the user to use.
  const focusWarning = useCallback((el: HTMLDivElement | null) => { el?.focus(); }, []);
  // Dismissing puts focus back on the button that opened the warning, not on <body>.
  const dismiss = () => { run.reset(); invoker.current?.focus(); };
  const warn = run.data;
  const tooBig = warn?.findings.some((f) => f.level === "too-big");

  if (!parquet) return null;
  // A plain table has no geometry to write, so it gets CSV only and no projection or clip.
  const spatial = isSpatialData(item);

  return (
    <Panel title="Export" note="Converted from the GeoParquet in your browser when you click.">
      <div className="divide-y divide-border overflow-hidden rounded-md border border-border bg-card">
        {exportFormatsFor(spatial, clip != null).map((f) => (
          <button key={f.id} type="button" aria-disabled={run.isPending} aria-busy={busy === f.id}
            onClick={(e) => {
              if (run.isPending) return;      // aria-disabled keeps it focusable, so guard the click
              invoker.current = e.currentTarget;
              run.mutate({ fmt: f.id });
            }}
            aria-label={`Download ${f.label}`} className={ROW}>
            <span className="font-medium">
              {f.label}
              <span className={ROW_SUB}>{f.hint}</span>
            </span>
            <span aria-hidden className="shrink-0 text-primary">{busy === f.id ? "…" : "↓"}</span>
          </button>
        ))}
      </div>
      {/* Always mounted: a live region created with its text is announced unreliably. Announces
          the end as well as the start, since neither is otherwise visible to a screen reader.
          The warning box below carries no live role for the same reason — moving focus into a
          labelled container is what announces it. */}
      <p role="status" aria-live="polite" className={`mt-1.5 ${C.muted} ${busy ? "" : "sr-only"}`}>
        {busy
          ? `preparing in your browser · the first one loads DuckDB${GDAL_FORMATS.has(busy) ? " and GDAL (~40 MB)" : " (~a few MB)"}`
          : run.isSuccess && !warn ? "export ready" : ""}
      </p>
      <div role="alert" className={run.error ? `mt-1.5 text-sm text-destructive` : "sr-only"}>
        {run.error ? `Download failed: ${run.error.message}` : ""}
      </div>
      {/* One per live run, registered from the ticket, so this covers the pre-flight phase too.
          An export started before the user navigated here is still theirs. */}
      {running.map((r) => (
        <button key={r.id} onClick={() => cancelRun(r.id)}
          className="mt-1 block text-sm text-muted-foreground hover:underline">
          Cancel {r.fmt} export{r.id === ticket.current ? "" : ` of ${r.stem}`}
        </button>
      ))}

      {spatial && <details className="mt-2 border-t border-border pt-2">
        <summary className="cursor-pointer text-sm text-muted-foreground">Projection &amp; area</summary>
        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-sm text-muted-foreground">
          <label className="flex items-center gap-1">
            Output CRS
            <UiSelect value={customEpsg ? "other" : String(epsg)} className="px-1.5 py-0.5"
              onValueChange={(v) => {
                if (v === "other") setPickedOther(true);
                else { setPickedOther(false); setExport({ crs: v === "4326" ? undefined : Number(v) }); }
              }}
              items={EPSG_ITEMS} />
          </label>
          {customEpsg && (
            <label className="flex items-center gap-1">
              EPSG:
              <CommitNumber min={1024} max={999999} value={epsg} autoFocus
                valid={(v) => Number.isInteger(v) && v >= 1024 && v <= 999999}
                onCommit={(v) => setExport({ crs: v === 4326 ? undefined : v })}
                className="w-24 rounded border border-input bg-card px-1.5 py-0.5 text-foreground" />
            </label>
          )}
        </div>
        {fullBbox && (
          <div className="mt-2 text-sm">
            <label className="flex items-center gap-1.5 text-muted-foreground">
              <input type="checkbox" checked={clip != null}
                onChange={(e) => setExport({ clip: e.target.checked ? fullBbox : undefined })} />
              Clip to an area (bbox, EPSG:4326)
            </label>
            {clip && (
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                {clip.map((v, i) => (
                  <label key={i} className="flex items-center gap-1 text-muted-foreground">
                    {BBOX_LABELS[i]}
                    <CommitNumber step="0.01" value={v}
                      valid={(x) => (i % 2 === 0 ? Math.abs(x) <= 180 : Math.abs(x) <= 90)}
                      onCommit={(x) => {
                        const next: Box = [clip[0], clip[1], clip[2], clip[3]];
                        next[i] = x;
                        setExport({ clip: next });
                      }}
                      className="w-24 rounded border border-input bg-card px-1.5 py-0.5 text-foreground" />
                  </label>
                ))}
                <button type="button" disabled={!readViewBounds}
                  onClick={() => { const b = readViewBounds?.(); if (b) setExport({ clip: b }); }}
                  className="text-primary disabled:text-muted-foreground">Use map view</button>
                <button type="button" onClick={() => setExport({ clip: fullBbox })} className="text-primary">reset</button>
              </div>
            )}
          </div>
        )}
      </details>}

      {warn && (
        <div aria-labelledby="dl-warn-title" aria-describedby="dl-warn-why" tabIndex={-1} ref={focusWarning}
          onKeyDown={(e) => { if (e.key === "Escape") dismiss(); }}
          className="mt-2 rounded-md border border-amber-500/50 bg-amber-500/10 p-2.5 text-sm">
          <div id="dl-warn-title" className="font-semibold text-amber-700 dark:text-amber-400">
            {findingsHeading(warn.findings, warn.fmt)}
          </div>
          <ul id="dl-warn-why" className="mt-1 list-disc space-y-0.5 pl-4 text-foreground">
            {warn.findings.map((f) => <li key={f.id}><b>{f.title}</b> {f.detail}</li>)}
          </ul>
          <div className="mt-2 flex flex-wrap gap-2">
            {/* GeoPackage shares the tab and the wasm instance, so it is no way out of a memory
                ceiling — only out of the limits the single-geometry formats impose. */}
            {!tooBig && holdsOneGeomType(warn.fmt) && (
              <button onClick={() => run.mutate({ fmt: "gpkg" })}
                className="rounded border border-border bg-primary px-2 py-0.5 text-primary-foreground hover:opacity-90">
                Use GeoPackage instead
              </button>
            )}
            {!warn.findings.some((f) => f.noForce) && (
              <button onClick={() => run.mutate({ fmt: warn.fmt, force: true })}
                className="rounded border border-border bg-card px-2 py-0.5 text-foreground hover:border-primary">
                Download anyway
              </button>
            )}
            <button onClick={dismiss} className="text-muted-foreground hover:underline">Cancel</button>
          </div>
        </div>
      )}
    </Panel>
  );
}
