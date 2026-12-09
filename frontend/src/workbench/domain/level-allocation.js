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
