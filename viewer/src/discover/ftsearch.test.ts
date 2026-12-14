// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";

const rows = { toArray: () => [{ id: "M-2", title: "Map", series: "M", pdf: null, score: 1.5 }] };
const stmt = { query: vi.fn(async (..._params: unknown[]) => rows), close: vi.fn(async () => {}) };
const conn = {
  query: vi.fn(async (sql: string) => (sql.startsWith("DESCRIBE") ? { toArray: () => [] } : rows)),
  prepare: vi.fn(async (_sql: string) => stmt),
};
const attach = vi.fn(async () => conn);
vi.mock("@/data/duckdb", () => ({ attach }));

const { searchPubs } = await import("./ftsearch");

beforeEach(() => vi.clearAllMocks());

describe("searchPubs", () => {
  it("returns nothing for an empty id list, without the engine", async () => {
    expect(await searchPubs("fault", [])).toEqual([]);
    expect(attach).not.toHaveBeenCalled();
  });

  it("binds the ids as one string parameter", async () => {
    const hits = await searchPubs("fault", ["M-2", "M-3"]);
    expect(hits).toEqual([{ id: "M-2", title: "Map", series: "M", pdf: undefined, score: 1.5 }]);
    expect(conn.prepare.mock.calls[0][0]).toContain("upper(d.id) IN (SELECT unnest(string_split(?, chr(31))))");
    expect(stmt.query).toHaveBeenCalledWith("M-2\x1fM-3");
    expect(stmt.close).toHaveBeenCalled();
  });

  it("runs a plain query when no filter limits the ids", async () => {
    await searchPubs("fault", null);
    expect(conn.prepare).not.toHaveBeenCalled();
    expect(conn.query.mock.calls.at(-1)![0]).not.toContain("string_split");
  });

  it("keeps the query error when close also fails", async () => {
    stmt.query.mockRejectedValueOnce(new Error("query failed"));
    stmt.close.mockRejectedValueOnce(new Error("close failed"));
    await expect(searchPubs("fault", ["M-2"])).rejects.toThrow("query failed");
  });
});
