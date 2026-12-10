import { describe, expect, it } from "vitest";
import { catalogLabel, catalogOptions } from "../src/workbench/domain/organization-catalog.js";
import E from "../src/workbench/domain/engine.js";
import data from "../src/workbench/domain/demo-data.json";

const catalog = {
  departments: [
    { key: "MKT", label: "已移除的市场部", enabled: false },
    { key: "OPS", label: "运营部", enabled: true },
  ],
  resources: [
    { key: "MRD", label: "市场费用", enabled: false },
    { key: "OPS COST", label: "运营费用", enabled: true },
  ],
};

describe("organization catalog", () => {
  it("offers enabled keys for new selections and preserves existing assignments", () => {
    expect(catalogOptions(catalog, "departments")).toEqual([catalog.departments[1]]);
    expect(catalogOptions(catalog, "departments", ["MKT", "LEGACY"])).toEqual([
      ...catalog.departments, { key: "LEGACY", label: "LEGACY", enabled: false },
    ]);
    expect(catalogLabel(catalog, "departments", "mkt")).toBe("已移除的市场部");
    expect(catalogLabel(catalog, "resources", "OPS COST")).toBe("运营费用");
    expect(catalogOptions({ departments: [], resources: [] }, "resources")).toEqual([]);
  });

  it("includes new departments in the workspace and keeps a retired classification on edit", () => {
    const state = E.createState(data, "working");
    state.organizationCatalog = structuredClone(catalog);
    const admin = { role: "admin" };
    const fields = {
      name: "运营费用项目", sector: "PCMO", resourceType: "OPS COST",
      department: "OPS", budget: 80, ownerId: "OPS-1", enabled: true, reason: "",
    };
    const [id] = E.applyAdminConfiguration(state, [], admin, [], [fields]);
    expect(E.selectView(state, admin).departments.OPS.totalInitiativeCount).toBe(1);
    state.organizationCatalog.resources[1].enabled = false;
    E.editAdminBudget(state, id, { ...fields, id, budget: 115 }, admin);
    expect(state.initiatives.find(item => item.id === id)).toMatchObject({ resourceType: "OPS COST", budget: 115 });
    expect(() => E.applyAdminConfiguration(state, [], admin, [], [{ ...fields, name: "已停用" }])).toThrow("资源类型必须");
  });
});
