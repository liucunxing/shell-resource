import E from "./engine.js";

export function initiativeDeleteStatus(item) {
  if (item._key?.startsWith("new:")) return "未开始";
  const workflow = item.workflow;
  if (workflow?.confirmed) return "已确认";
  if (workflow?.submitted) return "已提交 · 待确认";
  if (workflow?.requiresResubmission) return "待重新提交";
  if (workflow?.hasSavedDraft) return "已保存";
  if (!workflow) {
    const totals = E.totals([item]);
    if (totals.allocated || totals.otherBudget) return "已保存";
  }
  return "未开始";
}

