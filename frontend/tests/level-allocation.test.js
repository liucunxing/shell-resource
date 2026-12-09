import { expect, it } from "vitest";
import { availableDpf1, availableOilLevels, levelWeights } from "../src/workbench/domain/level-allocation.js";
import { allocateByHistory } from "../src/workbench/domain/history-allocation";

it("reads allowed oil levels from source data without inventing absent values", () => {
  expect(availableOilLevels([{ oil_level: "MS" }, { oil_level: "MS" }, { oil_level: "unknown" }, { oil_level: null }])).toEqual(["MS"]);
  expect(availableOilLevels([{ oil_level: "PA" }, { oil_level: "MS" }])).toEqual(["MS", "PA"]);
});

it("lists only DPF1 values with nonzero volume in the chosen year", () => {
  const rows = [
    { dealerId: "1", dpf1: "A", volume_2025: 3, volume_2026: 0 },
    { dealerId: "1", dpf1: "B", volume_2025: 0, volume_2026: 2 },
    { dealerId: "1", dpf1: "C", volume_2025: 4, volume_2026: null },
    { dealerId: "1", dpf1: "C", volume_2025: -4, volume_2026: null },
    { dealerId: "other", dpf1: "Outside", volume_2025: 100, volume_2026: 100 },
  ];
  expect(availableDpf1(rows, "2025", ["1"])).toEqual(["A"]);
  expect(availableDpf1(rows, "2026", ["1"])).toEqual(["B"]);
});

it("aggregates the selected levels before clipping and allocates zero to dealers without a match", () => {
  const weights = levelWeights([
    { dealerId: "1", dpf1: "A", c3_2025: 4 },
    { dealerId: "1", dpf1: "B", c3_2025: -1 },
    { dealerId: "2", dpf1: "A", c3_2025: 1 },
    { dealerId: "3", dpf1: "C", c3_2025: 8 },
  ], "c3_2025", "dpf1", ["A", "B"]);
  const dealers = ["1", "2", "3"].map(id => ({ id, history: { c32025: weights.get(id) || 0 } }));
  const result = allocateByHistory(dealers.map(({ id }) => ({ dealerId: id, amount: 0 })), dealers, 10000, "c32025");
  expect(result.rows.map(row => row.amount)).toEqual([75, 25, 0]);
  expect(result.hasHistory).toBe(true);
});
