// Aggregate first; negative net dealer weights are clipped only after aggregation.
export function levelWeights(records, field, dimension, values) {
  const selected = new Set(values);
  const result = new Map();
  for (const row of records) {
    if (!selected.has(row[dimension])) continue;
    const value = row[field];
    if (typeof value !== "number" || !Number.isFinite(value)) continue;
    result.set(row.dealerId, (result.get(row.dealerId) || 0) + value);
  }
  return result;
}

// The source owns the values; the business scope permits only PA and MS.
export function availableOilLevels(records) {
  return [...new Set(records.map((row) => row.oil_level).filter((value) => value === "PA" || value === "MS"))].sort();
}

export function availableDpf1(records, year, dealerIds) {
  const volume = `volume_${year}`;
  const totals = new Map();
  const selected = new Set(dealerIds.map(String));
  for (const row of records) {
    if (!selected.has(String(row.dealerId))) continue;
    if (!row.dpf1 || typeof row[volume] !== "number" || !Number.isFinite(row[volume])) continue;
    totals.set(row.dpf1, (totals.get(row.dpf1) || 0) + row[volume]);
  }
  return [...totals].filter(([, value]) => value !== 0).map(([name]) => name).sort();
}
