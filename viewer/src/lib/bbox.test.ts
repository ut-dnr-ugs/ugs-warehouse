import { describe, expect, it } from "vitest";
import { bboxRing, contains, overlaps, to2d, toBbox, union } from "./bbox";

describe("bbox", () => {
  it("reads the max corner of a 3D bbox after its heights", () => {
    expect(to2d([-112, 40, -111, 41])).toEqual([-112, 40, -111, 41]);
    expect(to2d([-112, 40, 1200, -111, 41, 1500])).toEqual([-112, 40, -111, 41]);
    expect(to2d([1, 2, 3])).toBeUndefined();
  });
  it("overlaps boxes that share area or an edge, not ones apart", () => {
    expect(overlaps([0, 0, 2, 2], [1, 1, 3, 3])).toBe(true);
    expect(overlaps([0, 0, 1, 1], [1, 0, 2, 1])).toBe(true);
    expect(overlaps([0, 0, 1, 1], [2, 2, 3, 3])).toBe(false);
  });
  it("contains points inside or on the edge", () => {
    expect(contains([0, 0, 1, 1], 0.5, 0.5)).toBe(true);
    expect(contains([0, 0, 1, 1], 1, 1)).toBe(true);
    expect(contains([0, 0, 1, 1], 1.1, 0.5)).toBe(false);
  });
  it("unions boxes, or none", () => {
    expect(union([[0, 0, 1, 1], [-1, 0.5, 0.5, 2]])).toEqual([-1, 0, 1, 2]);
    expect(union([])).toBeUndefined();
  });

  it("reads a clip from the URL only when it is four finite numbers", () => {
    expect(toBbox([-112, 40, -111, 41])).toEqual([-112, 40, -111, 41]);
    expect(toBbox([-112, 40, -111])).toBeUndefined();
    expect(toBbox(["-112", 40, -111, 41])).toBeUndefined();
    expect(toBbox([-112, 40, Infinity, 41])).toBeUndefined();
    expect(toBbox("-112,40,-111,41")).toBeUndefined();
  });

  it("orders inverted edges and clamps a clip to the globe", () => {
    expect(toBbox([-111, 41, -112, 40])).toEqual([-112, 40, -111, 41]);
    expect(toBbox([-200, -95, 190, 95])).toEqual([-180, -90, 180, 90]);
  });

  it("closes the ring of a box", () => {
    expect(bboxRing([0, 1, 2, 3])).toEqual([[[0, 1], [2, 1], [2, 3], [0, 3], [0, 1]]]);
  });
});
