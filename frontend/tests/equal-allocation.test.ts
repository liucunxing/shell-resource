import { describe, expect, it } from "vitest";
import { allocateEqually } from "../src/workbench/domain/equal-allocation";

describe("equal dealer allocation", () => {
  it("splits the available budget across all 100 selected dealers", () => {
    const rows = Array.from({ length: 100 }, (_, i) => ({ dealerId: String(i), amount: 0, note: "保留" }));
    const result = allocateEqually(rows, 100_000);
    expect(result.every(row => row.amount === 10 && row.note === "保留")).toBe(true);
    expect(rows.every(row => row.amount === 0)).toBe(true);
  });
  it("distributes remaining yuan in roster order and handles small or zero budgets", () => {
    const rows = ["a", "b", "c"].map(dealerId => ({ dealerId, amount: 0 }));
    expect(allocateEqually(rows, 1000).map(row => row.amount)).toEqual([4, 3, 3]);
    expect(allocateEqually(rows, 200).map(row => row.amount)).toEqual([1, 1, 0]);
    expect(allocateEqually(rows, 0).map(row => row.amount)).toEqual([0, 0, 0]);
  });
  it("rejects invalid amounts and empty rosters", () => {
    expect(() => allocateEqually([], 100)).toThrow();
    expect(() => allocateEqually([{ dealerId: "a", amount: 0 }], -100)).toThrow();
    expect(() => allocateEqually([{ dealerId: "a", amount: 0 }], 150)).toThrow();
  });
});
