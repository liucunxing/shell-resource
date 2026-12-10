type AllocationRow = { dealerId: string; amount: number; note?: string };

/** Distribute whole yuan across every selected dealer, preserving the exact budget. */
export function allocateEqually(rows: AllocationRow[], availableCents: number): AllocationRow[] {
  if (!Number.isSafeInteger(availableCents) || availableCents < 0 || availableCents % 100 !== 0)
    throw Error("可分配预算须为非负整数元，无法辅助填充。");
  if (!rows.length) throw Error("请先选择经销商。");
  const availableYuan = availableCents / 100;
  const amount = Math.floor(availableYuan / rows.length);
  const remainder = availableYuan % rows.length;
  return rows.map((row, index) => ({ ...row, amount: amount + (index < remainder ? 1 : 0) }));
}
