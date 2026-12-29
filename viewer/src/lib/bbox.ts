// Bounding-box tests in lon/lat, [west, south, east, north]. Here rather than maplibre's
// LngLatBounds because the export and offline-table code use them on pages that load no map.

export type Bbox = readonly [number, number, number, number];

/** A STAC bbox as [w, s, e, n]: 2D as is, 3D [w, s, zmin, e, n, zmax] without its heights. */
export function to2d(b: readonly number[] | undefined): [number, number, number, number] | undefined {
  if (b?.length === 4) return [b[0], b[1], b[2], b[3]];
  if (b?.length === 6) return [b[0], b[1], b[3], b[4]];
  return undefined;
}

/** The first four numbers of `v` as a box (a URL param), or undefined. Edges are ordered and
 *  clamped to the globe: a hand-typed W > E, or a zoomed-out map's bounds past ±180, would
 *  otherwise reach ST_MakeEnvelope and export nothing. */
export function toBbox(v: unknown): [number, number, number, number] | undefined {
  if (!Array.isArray(v) || v.length < 4) return undefined;
  const [w, s, e, n]: unknown[] = v;
  if (typeof w !== "number" || typeof s !== "number" || typeof e !== "number" || typeof n !== "number"
    || ![w, s, e, n].every(Number.isFinite)) return undefined;
  const lon = (x: number) => Math.min(180, Math.max(-180, x));
  const lat = (y: number) => Math.min(90, Math.max(-90, y));
  return [lon(Math.min(w, e)), lat(Math.min(s, n)), lon(Math.max(w, e)), lat(Math.max(s, n))];
}

/** A [w,s,e,n] box as a closed rectangle ring (GeoJSON Polygon coordinates). */
export const bboxRing = (b: readonly number[]): GeoJSON.Position[][] =>
  [[[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]], [b[0], b[1]]]];

/** Whether two boxes share any area (touching edges count). */
export const overlaps = (a: Bbox, b: Bbox): boolean =>
  a[0] <= b[2] && a[2] >= b[0] && a[1] <= b[3] && a[3] >= b[1];

/** Whether a point lies in a box (on the edge counts). */
export const contains = (b: Bbox, lon: number, lat: number): boolean =>
  b[0] <= lon && lon <= b[2] && b[1] <= lat && lat <= b[3];

/** The box around every box given, or undefined for none. */
export function union(boxes: readonly (readonly number[])[]): [number, number, number, number] | undefined {
  const u: [number, number, number, number] = [Infinity, Infinity, -Infinity, -Infinity];
  for (const b of boxes) {
    u[0] = Math.min(u[0], b[0]); u[1] = Math.min(u[1], b[1]); u[2] = Math.max(u[2], b[2]); u[3] = Math.max(u[3], b[3]);
  }
  return Number.isFinite(u[0]) ? u : undefined;
}
