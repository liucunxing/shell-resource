import { isHistoricalOutput, wholeMetric } from "./metric-precision";
import { catalogLabel } from "./organization-catalog";
import E from "./engine.js";
import { departmentExpenseFields, departmentHistoryResources } from "./history-permissions";
import { SECTORS } from "./sectors.js";
("use strict");
const esc = (v) =>
  String(v == null ? "" : v).replace(
    /[&<>"']/g,
    (c) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[c],
  );
const num = (v) =>
  Number(v || 0).toLocaleString("zh-CN", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const toDisplayUnit = (value) =>
  Number.isFinite(value) ? value / 1000 : value;
const sum = (items) =>
  items.reduce(
    (n, i) => n + (i.rows || []).reduce((a, r) => a + E.cents(r.amount), 0),
    0,
  ) / 100;
function scope(state, identity) {
  const view = E.selectView(state, identity);
  const items = view.initiatives;
  const deps = Object.values(view.departments);
  const departmentNames = E.departments(identity).map(key => catalogLabel(state.organizationCatalog, "departments", key));
  const published = deps.filter(
    (d) =>
      Number(d.publishedCount) > 0 ||
      d.latestPublishedVersionId ||
      d.latestVersionId ||
      d.activeVersionId ||
      d.snapshot,
  ).length;
  const basisLabel =
    identity.role === "management"
      ? `各部门最新发布版本 · ${published}/${deps.length} 部门已发布`
      : identity.role === "admin"
        ? "全部项目当前工作稿 · 只读"
        : "当前工作方案 · 2027 规划";
  return {
    items,
    basisLabel,
    scopeLabel:
      identity.role === "management"
        ? `${(identity.sectors || []).join(" / ")} 已授权业务线`
        : identity.role === "admin"
          ? "全公司当前分配"
          : identity.role === "owner"
            ? `${departmentNames.join("、")} / ${identity.ownerId} 本人方案`
            : departmentNames.join("、") + " 本部门",
    coverage: {
      published,
      total: deps.length,
    },
  };
}
function dimensions(identity) {
  return identity.role === "management"
    ? ["initiative", "sector", "department"]
    : ["initiative", "sector"];
}
function analytics(state, identity, dimension = "sector") {
  if (!identity || !["lead", "management"].includes(identity.role))
    throw Error("当前角色无权查看分配分析。");
  const s = scope(state, identity),
    availableDimensions = dimensions(identity);
  if (!availableDimensions.includes(dimension))
    throw Error("无权查看该分析维度。");
  const groups = new Map();
  s.items.forEach((i) => {
    const id =
      dimension === "initiative" ? i.id : String(i[dimension] || "未分类");
    if (!groups.has(id))
      groups.set(id, {
        id,
        label:
          dimension === "initiative"
            ? `${i.name} · ${i.sector} / ${catalogLabel(state.organizationCatalog, "resources", i.resourceType)} · ${i.id}`
            : dimension === "department" ? catalogLabel(state.organizationCatalog, "departments", id) : id,
        amount: 0,
        initiativeIds: [],
      });
    const row = groups.get(id);
    row.amount += E.cents(sum([i]));
    row.initiativeIds.push(i.id);
  });
  const total = sum(s.items),
    rows = [...groups.values()]
      .map((r) => ({
        ...r,
        amount: r.amount / 100,
        share: total ? r.amount / 100 / total : 0,
      }))
      .sort((a, b) => b.amount - a.amount || a.id.localeCompare(b.id));
  return {
    ...s,
    items: undefined,
    dimension,
    availableDimensions,
    rows,
    total,
    emptyMessage: total ? "" : "当前范围尚无经销商分配金额。",
  };
}
function groupDetail(state, identity, dimension, id) {
  const model = analytics(state, identity, dimension),
    group = model.rows.find((r) => r.id === id);
  if (!group) throw Error("该分组不存在或不在权限范围。");
  const allowed = new Set(group.initiativeIds);
  return scope(state, identity)
    .items.filter((i) => allowed.has(i.id))
    .map((i) => ({
      id: i.id,
      name: i.name,
      department: catalogLabel(state.organizationCatalog, "departments", i.department),
      sector: i.sector,
      resourceType: catalogLabel(state.organizationCatalog, "resources", i.resourceType),
      budget: i.budget,
      allocated: sum([i]),
    }));
}
const dimensionLabels = {
  initiative: "Initiative",
  sector: "Sector",
  department: "部门",
};
function renderAnalytics(model, options = {}) {
  const dimension = options.dimension || model.dimension || "sector",
    top = model.rows.slice(0, 10);
  return `<section class="panel analytics-panel"><div class="panel-head"><div><h2>分配结构</h2><p>${esc(model.scopeLabel)} · ${esc(model.basisLabel)}</p></div><div class="toolbar">${model.availableDimensions.map((d) => `<button class="button ${dimension === d ? "primary" : ""}" data-action="chart-dimension" data-dimension="${d}" aria-pressed="${dimension === d}">${dimensionLabels[d]}</button>`).join("")}</div></div><div class="analytics-summary"><strong>${num(model.total)}</strong><span>经销商实际分配合计 · 占比分母为当前可见范围全部经销商分配，不含预留与非经销商安排</span></div>${model.emptyMessage ? `<div class="empty">${esc(model.emptyMessage)}</div>` : `<div class="analytics-bars" role="list" aria-label="分配金额占比">${top.map((r) => `<button role="listitem" class="analytics-bar-row" data-action="chart-select" data-id="${esc(r.id)}"><span class="analytics-bar-label">${esc(r.label)}</span><span class="analytics-bar-track"><span class="analytics-bar-fill" style="display:block;width:${Math.max(0, Math.min(100, r.share * 100))}%;height:100%;background:var(--accent,#c49b36)"></span></span><span class="analytics-bar-value">${num(r.amount)} <strong>${(r.share * 100).toFixed(1)}%</strong></span></button>`).join("")}</div>${model.rows.length > 10 ? '<p class="muted">图表仅展示金额前 10 项；百分比分母仍为全量分配，因此图中占比不一定合计 100%。下方列出全部项目。</p>' : ""}<details class="analytics-ranking"><summary>全部排行 · ${model.rows.length} 项</summary><div class="table-scroll"><table><thead><tr><th>分组</th><th>分配金额</th><th>占比（%）</th><th>Initiative 数</th></tr></thead><tbody>${model.rows.map((r) => `<tr><td><button class="button" data-action="chart-select" data-id="${esc(r.id)}">${esc(r.label)}</button></td><td>${num(r.amount)}</td><td>${(r.share * 100).toFixed(1)}</td><td>${r.initiativeIds.length}</td></tr>`).join("")}</tbody></table></div></details>`}</section>`;
}
const cols = (entries) => entries.map(([key, label]) => ({ key, label }));
const legacyReasons = {
  reserve: "新增经销商预留",
  unallocated: "无法分配到经销商",
  other: "其他支出",
};
function otherBudgetRows(item) {
  if (Array.isArray(item.otherBudgets))
    return item.otherBudgets.map((r) => ({
      id: r.id,
      reasonId: r.reasonId,
      amount: r.amount,
      note: r.note || "",
    }));
  const rows = [];
  if (Number(item.reserve) > 0)
    rows.push({
      id: "legacy-reserve",
      reasonId: "reserve",
      amount: item.reserve,
      note: item.reserveNote || "",
    });
  if (Number(item.nonDealer) > 0)
    rows.push({
      id: "legacy-non-dealer",
      reasonId: "other",
      amount: item.nonDealer,
      note: item.nonDealerNote || "",
    });
  return rows;
}
function reasonLabel(state, reasonId) {
  const reasons = Array.isArray(state.budgetReasons) ? state.budgetReasons : [];
  const found = reasons.find((r) => r && r.id === reasonId);
  return found
    ? found.label || found.name || found.id
    : legacyReasons[reasonId] || String(reasonId || "");
}
function rawData(state, identity, data, tab) {
  const s = scope(state, identity),
    admin = identity.role === "admin";
  tab = tab || (admin ? "budgets" : "allocations");
  const tabs = [
    ["allocations", "分配明细"], ["budgets", "预算明细"],
    ["other-budgets", "其他预算明细"], ["history", "历史数据"],
  ].map(([id, label]) => ({ id, label }));
  if (!tabs.some((t) => t.id === tab))
    throw Error("当前角色无权查看该数据表。");
  const model = {
    title: "原始数据",
    tab,
    scopeLabel: s.scopeLabel,
    basisLabel: s.basisLabel,
    tabs,
    columns: [],
    rows: [],
    notes: ["单位：Vol 为 KL；C3 为 K$，资源为K$；Yield 为 C3（美元）/ 历史投资（美元），历史投资已按配置汇率统一为美元，仅作表现参考。"],
    allowExport: true,
  };
  const common = [
    ["initiativeId", "Initiative ID"],
    ["initiative", "Initiative"],
    ["department", "部门"],
    ["ownerId", "Owner"],
    ["sector", "Sector"],
    ["resourceType", "资源类型"],
  ];
  const base = (i) => ({
    initiativeId: i.id,
    initiative: i.name,
    department: catalogLabel(state.organizationCatalog, "departments", i.department),
    ownerId: i.ownerId,
    sector: i.sector,
    resourceType: catalogLabel(state.organizationCatalog, "resources", i.resourceType),
  });
  if (tab === "allocations") {
    const dealerNames = new Map(
      data.dealers.map((dealer) => [String(dealer.id), dealer.name || ""]),
    );
    model.columns = cols([
      ...common,
      ["dealerCode", "经销商编码"],
      ["dealerName", "经销商名称"],
      ["amount", "分配金额"],
      ["note", "业务说明"],
    ]);
    model.rows = s.items.flatMap((i) =>
      (i.rows || []).map((r) => ({
        ...base(i),
        dealerId: r.dealerId,
        dealerCode: r.dealerId,
        dealerName: dealerNames.get(String(r.dealerId)) || "—",
        amount: r.amount,
        note: r.note || "",
      })),
    );
    model.notes.push("仅经销商分配明细；预留与非经销商安排见预算明细。");
  } else if (tab === "budgets") {
    model.columns = cols([
      ...common,
      ["budget", "预算 ($)"],
      ["allocated", "已分配到经销商"],
      ["otherBudgetTotal", "其他预算合计"],
    ]);
    model.rows = s.items.map((i) => ({
      ...base(i),
      budget: i.budget,
      allocated: sum([i]),
      otherBudgetTotal: otherBudgetRows(i).reduce((total, row) => total + Number(row.amount || 0), 0),
    }));
  } else if (tab === "other-budgets") {
    model.columns = cols([
      ...common,
      ["otherBudgetReason", "其他预算原因"],
      ["otherBudgetAmount", "其他预算金额"],
      ["otherBudgetNote", "原因说明"],
    ]);
    model.rows = s.items.flatMap((i) =>
      otherBudgetRows(i).map((row) => ({
        ...base(i),
        otherBudgetReason: reasonLabel(state, row.reasonId),
        otherBudgetAmount: row.amount,
        otherBudgetNote: row.note || "",
      })),
    );
    model.notes.push("每一行对应一条其他预算安排；同一 Initiative 可有多条。");
  } else {
    const resourceTypes = ["MRD", "SP&A", "ICE Rebate", "Capex"];
    let configured = [];
    let expenseScope = "仅公共指标";
    if (identity.role === "management") {
      const sectors = identity.sectors;
      if (Array.isArray(sectors) && sectors.length && new Set(sectors).size === sectors.length
        && sectors.every(sector => SECTORS.includes(sector))) {
        configured = resourceTypes;
        expenseScope = "按授权业务线";
      }
    } else if (["owner", "lead"].includes(identity.role)) {
      configured = E.departments(identity.department).flatMap(department =>
        departmentHistoryResources(state.historyResourcesByDepartment || {}, department),
      );
      expenseScope = "按授权部门";
    } else if (admin && SECTORS.includes(identity.affiliation_sector)
      && identity.affiliation_department) {
      const limit = departmentExpenseFields(state.departmentResources || {}, identity.affiliation_sector, identity.affiliation_department);
      configured = identity.history_resources == null ? limit : limit.filter(field => identity.history_resources.includes(field));
      expenseScope = identity.affiliation_sector + " / " + catalogLabel(state.organizationCatalog, "departments", identity.affiliation_department);
    }
    if (Array.isArray(identity.historyExpenseResources)) configured = identity.historyExpenseResources;
    // API responses are already filtered. Never recreate an absent protected column.
    const resources = resourceTypes.filter(resource => configured.includes(resource)
      && (state.scenario !== "api" || data.dealers.some(dealer =>
        Object.hasOwn(dealer.history?.resources2025 || {}, resource)
        || Object.hasOwn(dealer.history?.resources2026Ytd || {}, resource))));
    const history = [
      ["vol2024", "2024 Vol (KL)"],
      ["c32024", "2024 C3 (K$)"],
      ["vol2025", "2025 Vol (KL)"],
      ["c32025", "2025 C3 (K$)"],
      ["vol2026Ytd", "2026 YTD Vol (KL)"],
      ["c32026Ytd", "2026 YTD C3 (K$)"],
    ];
    model.columns = cols([
      ["sector", "业务线"],
      ["dealerCode", "经销商编码"],
      ["dealerName", "经销商名称"],
      ["sd", "SD"],
      ...(data.dealers.some((d) => String(d.sector || "").toUpperCase() === "PCMO") ? [["rsm", "RSM"]] : []),
      ["status", "状态"],
      ...history,
      ["yoyVol2425", "2025 vs 2024 Delivery Vol YoY (%)"],
      ["yoyC32425", "2025 vs 2024 C3 YoY (%)"],
      ["totalInvestment2025", "2025 历史投资总额 (K$)"],
      ["totalInvestment2026Ytd", "2026 YTD 历史投资总额 (K$)"],
      ...resources.map((r) => ["resource_" + r, "2025 " + catalogLabel(state.organizationCatalog, "resources", r) + " (K$)"]),
      ...resources.map((r) => ["resource2026_" + r, "2026 YTD " + catalogLabel(state.organizationCatalog, "resources", r) + " (K$)"]),
      ["yield", "Yield"],
    ]);
    model.rows = data.dealers.map((d) => {
      const h = d.history || {},
        row = { sector: d.sector || "—", dealerCode: d.id, dealerName: d.name || "—", dealerId: d.id,
          sd: d.sd || "—", rsm: String(d.sector || "").toUpperCase() === "PCMO" ? d.rsm || "—" : "—", status: d.status || "—" };
      history.forEach(([k]) => (row[k] = toDisplayUnit(h[k])));
      row.yoyVol2425 = Number.isFinite(h.yoyVol2425) ? h.yoyVol2425 : null;
      row.yoyC32425 = Number.isFinite(h.yoyC32425) ? h.yoyC32425 : null;
      row.totalInvestment2025 = toDisplayUnit(h.totalInvestment2025);
      row.totalInvestment2026Ytd = toDisplayUnit(h.totalInvestment2026Ytd);
      resources.forEach(
        (r) =>
          (row["resource_" + r] = toDisplayUnit((h.resources2025 || {})[r])),
      );
      resources.forEach(
        (r) =>
          (row["resource2026_" + r] = toDisplayUnit((h.resources2026Ytd || {})[r])),
      );
      row.yield = Number.isFinite(h.yield) && h.yield > 0 ? h.yield : null;
      return row;
    });
    model.scopeLabel = `授权经销商历史 · ${expenseScope}`;
    model.basisLabel = `源历史数据 · 共 ${new Set(data.dealers.map((d) => String(d.id))).size} 家经销商 / ${data.dealers.length} 条业务线记录`;
    model.notes.push(
      "2024、2025 为全年；2026 为 YTD 累计，不默认同比或年化。",
      "Yield 向所有角色只读开放，仅在 C3 与完整历史投资总额均大于 0 时计算比值，不转换为百分比。",
      "经销商范围由服务端业务授权确定；历史投资总额、Vol、C3、Yield 为公共参考指标。",
      `${catalogLabel(state.organizationCatalog, "resources", "SP&A")} 使用全部历史合计，暂不按部门拆分。`,
      "最高管理层可查看授权业务线内全部费用大类，Owner 和部门负责人按授权部门查看对应费用大类。",
    );
  }
  return model;
}
function historyReference(state, identity, data, dealerId, sector) {
  const model = rawData(state, identity, data, "history");
  const matches = model.rows.filter((r) => String(r.dealerId) === String(dealerId) && (sector === undefined || r.sector === sector));
  if (matches.length > 1) throw Error("该经销商有多条业务线历史，请先选择业务线。");
  const row = matches[0];
  if (!row) throw Error("经销商不存在或不在历史数据权限范围。");
  return {
    dealerId: row.dealerId,
    sector: row.sector,
    scopeLabel: model.scopeLabel,
    yield: row.yield,
    totalInvestment2025: row.totalInvestment2025,
    totalInvestment2026Ytd: row.totalInvestment2026Ytd,
    yoyVol2425: row.yoyVol2425,
    yoyC32425: row.yoyC32425,
    periods: [
      {
        label: "2024 全年",
        vol: row.vol2024,
        c3: row.c32024,
        comparable: true,
      },
      {
        label: "2025 全年",
        vol: row.vol2025,
        c3: row.c32025,
        comparable: true,
      },
      {
        label: "2026 YTD",
        vol: row.vol2026Ytd,
        c3: row.c32026Ytd,
        comparable: false,
      },
    ],
    resources: model.columns
      .filter((c) => c.key.startsWith("resource_"))
      .map((c) => ({ label: c.label, amount: row[c.key] })),
    resources2026Ytd: model.columns
      .filter((c) => c.key.startsWith("resource2026_"))
      .map((c) => ({ label: c.label, amount: row[c.key] })),
    allResources: model.columns.filter(column => column.key.startsWith("resource_")).length === 4,
  };
}
function filterHistoryRows(rows, { dealerCode = "", dealerName = "", sector = "" } = {}) {
  const codeQuery = String(dealerCode).trim().toLocaleLowerCase();
  const nameQuery = String(dealerName).trim().toLocaleLowerCase();
  return rows.filter(
    (row) =>
      (!sector || row.sector === sector) &&
      (!codeQuery ||
        String(row.dealerCode ?? "")
          .toLocaleLowerCase()
          .includes(codeQuery)) &&
      (!nameQuery ||
        String(row.dealerName ?? "")
          .toLocaleLowerCase()
          .includes(nameQuery)),
  );
}
function filterBudgetRows(
  rows,
  { initiative = "", department = "", owner = "" } = {},
) {
  const initiativeQuery = String(initiative).trim().toLocaleLowerCase();
  const departmentQuery = String(department).trim().toLocaleLowerCase();
  const ownerQuery = String(owner).trim().toLocaleLowerCase();
  return rows.filter(
    (row) =>
      (!initiativeQuery ||
        String(row.initiative ?? "")
          .toLocaleLowerCase()
          .includes(initiativeQuery)) &&
      (!departmentQuery ||
        String(row.department ?? "")
          .toLocaleLowerCase()
          .includes(departmentQuery)) &&
      (!ownerQuery ||
        String(row.ownerId ?? "")
          .toLocaleLowerCase()
          .includes(ownerQuery)),
  );
}
function filterRows(model, search = "") {
  if (model.tab === "history" && search && typeof search === "object") {
    return filterHistoryRows(model.rows, search);
  }
  if (model.tab === "budgets" && search && typeof search === "object") {
    return filterBudgetRows(model.rows, search);
  }
  const q = String(search).trim().toLocaleLowerCase();
  return q
    ? model.rows.filter((r) =>
        model.columns.some((c) =>
          String(r[c.key] ?? "")
            .toLocaleLowerCase()
            .includes(q),
        ),
      )
    : model.rows.slice();
}
function csv(model, search = "") {
  const quote = (v) => {
    let value = String(v ?? "");
    if (/^[\s\u0000-\u001f]*[=+\-@]/.test(value)) value = "'" + value;
    return '"' + value.replace(/"/g, '""') + '"';
  };
  return (
    "\ufeff" +
    [
      model.columns.map((c) => quote(c.label)).join(","),
      ...filterRows(model, search).map((r) =>
        model.columns.map((c) => quote(c.key === "yield" && typeof r[c.key] === "number" ? r[c.key].toFixed(1) : r[c.key])).join(","),
      ),
    ].join("\r\n")
  );
}
function renderRaw(model, { search = "", page = 1, pageSize = 15 } = {}) {
  const rows = filterRows(model, search),
    size = Math.max(1, Math.min(100, Math.floor(Number(pageSize) || 15))),
    pages = Math.max(1, Math.ceil(rows.length / size));
  page = Math.max(1, Math.min(pages, Math.floor(Number(page) || 1)));
  return `<section class="panel raw-panel"><div class="panel-head"><div><h2>${esc(model.title)}</h2><p>${esc(model.scopeLabel)} · ${esc(model.basisLabel)}</p></div><button class="button" data-action="raw-export">导出当前筛选 CSV</button></div><div class="toolbar">${model.tabs.map((t) => `<button class="button ${t.id === model.tab ? "primary" : ""}" data-action="raw-tab" data-tab="${t.id}" aria-pressed="${t.id === model.tab}">${esc(t.label)}</button>`).join("")}<label>搜索 <input id="raw-search" type="search" value="${esc(search)}" placeholder="搜索当前权限内的数据" /></label></div><div class="table-scroll"><table><thead><tr>${model.columns.map((c) => `<th>${esc(c.label)}</th>`).join("")}</tr></thead><tbody>${
    rows
      .slice((page - 1) * size, page * size)
      .map(
        (r) =>
          `<tr>${model.columns.map((c) => `<td>${typeof r[c.key] === "number" ? (c.key === "yield" ? r[c.key].toFixed(1) : isHistoricalOutput(c.key) ? wholeMetric(r[c.key]) : num(r[c.key])) : esc(r[c.key])}</td>`).join("")}</tr>`,
      )
      .join("") ||
    `<tr><td colspan="${model.columns.length}">暂无匹配数据</td></tr>`
  }</tbody></table></div><div class="toolbar raw-pagination"><span>共 ${rows.length} 行 · 第 ${page} / ${pages} 页</span><button class="button" data-action="raw-page" data-page="${page - 1}" ${page === 1 ? "disabled" : ""}>上一页</button><button class="button" data-action="raw-page" data-page="${page + 1}" ${page === pages ? "disabled" : ""}>下一页</button></div><div class="raw-notes">${model.notes.map((n) => `<p class="muted">${esc(n)}</p>`).join("")}</div></section>`;
}
export default {
  analytics,
  groupDetail,
  renderAnalytics,
  rawData,
  historyReference,
  renderRaw,
  filterHistoryRows,
  filterBudgetRows,
  filterRows,
  csv,
};
