import { describe, expect, it, vi } from "vitest";
import ExcelJS from "exceljs";
import {
  exportWorkbook,
  previewImport,
  parseAdminRows,
} from "../src/workbench/domain/admin-bulk-excel";
const user = [
  "reviewer.demo@example.test",
  "模板测试用户",
  "management",
  "",
  "PCMO,OEM",
  "启用",
  "PCMO",
  "MKT",
  "默认",
];
const initiative = {
  id: "5",
  name: "模板项目",
  sector: "PCMO",
  department: "MKT",
  resourceType: "MRD",
  ownerId: "owner.demo@example.test",
  budget: 100000,
  enabled: true,
};
describe("administrator batch templates", () => {
  it.each([["BTL", "SP&A"], ["CAPEX", "Capex"]])("resolves %s on new rows and preserves original project keys", (legacy, canonical) => {
    const cells = ["", initiative.name, "PCMO", "MKT", legacy.toLowerCase(), initiative.ownerId, "10", "启用", "调整"];
    const parse = (cells, context = {}) => parseAdminRows("initiatives", [{ rowNumber: 2, cells }], context);
    expect(parse(cells).items[0].resourceType).toBe(canonical);
    cells[0] = initiative.id;
    cells[4] = canonical;
    const result = parse(cells, { initiatives: [{ ...initiative, resourceType: legacy }] });
    expect(result.errors).toEqual([]);
    expect(result.items[0].resourceType).toBe(legacy);
  });
  it("limits historical fee access to the source fields when resolving aliases and catalog labels", () => {
    const organizationCatalog = {
      departments: [{ key: "MKT", label: "市场部", enabled: true }],
      resources: [
        { key: "SP&A", label: "推广费用", enabled: true },
        { key: "Capex", label: "资本费用", enabled: true },
        { key: "NEW", label: "新增规划费用", enabled: true },
      ],
    };
    const parse = history => parseAdminRows("users", [{ rowNumber: 2, cells: [
      ...user.slice(0, 2), "admin", "", "", "启用", "PCMO", "市场部", history,
    ] }], { organizationCatalog });
    expect(parse("bTl,CAPEX").items[0].history_resources).toEqual(["SP&A", "Capex"]);
    expect(parse("推广费用").items[0].history_resources).toEqual(["SP&A"]);
    expect(parse("新增规划费用").errors[0].message).toContain("历史费用权限");
  });
  it("accepts optional reasons and requires current-version IDs", () => {
    const row = {
      rowNumber: 2,
      cells: [
        "5",
        "模板项目",
        "PCMO",
        "MKT",
        "MRD",
        "owner.demo@example.test",
        "100000",
        "启用",
        "",
      ],
    };
    expect(parseAdminRows("initiatives", [row], { initiatives: [initiative] }).items).toEqual([]);
    row.cells[6] = "100001";
    expect(parseAdminRows("initiatives", [row], { initiatives: [initiative] }).items[0])
      .toMatchObject({ id: 5, budget: 100001, reason: "" });
    expect(
      parseAdminRows("initiatives", [row], { initiatives: [] }).errors[0]
        .message,
    ).toContain("当前规划版本");
  });
  it("accepts catalog names and codes and keeps retired assignments on the original initiative", () => {
    const organizationCatalog = {
      departments: [{ key: "CHANNEL", label: "渠道部", enabled: true }],
      resources: [{ key: "TRD", label: "渠道投入", enabled: false }],
    };
    const context = {
      organizationCatalog,
      initiatives: [{ ...initiative, department: "CHANNEL", resourceType: "TRD" }],
    };
    const cells = ["5", "项目", "PCMO", "渠道部", "渠道投入", initiative.ownerId, "0", "启用", "调整"];
    const parse = (values) => parseAdminRows("initiatives", [{ rowNumber: 2, cells: values }], context);
    expect(parse(cells).items[0]).toMatchObject({ department: "CHANNEL", resourceType: "TRD" });
    expect(parse(["", ...cells.slice(1)]).errors).toHaveLength(1);
    expect(parse(["5", "项目", "PCMO", "CHANNEL", "TRD", ...cells.slice(5)]).errors).toEqual([]);
    const userCells = [...user];
    userCells[7] = "渠道部";
    expect(parseAdminRows("users", [{ rowNumber: 2, cells: userCells }], context).items[0])
      .toMatchObject({ affiliation_department: "CHANNEL" });
  });
  it("allows administrators to leave organization and scope blank", () => {
    const cells = [...user.slice(0, 2), "admin", "", "", "启用", "", "", ""];
    const parse = () => parseAdminRows("users", [{ rowNumber: 2, cells }]);
    expect(parse().items[0]).toMatchObject({
      role: "admin", department: [], sector: [], affiliation_sector: null,
      affiliation_department: null, history_resources: null,
    });
    cells[4] = "PCMO";
    expect(parse().errors[0].message).toContain("请留空");
  });
  it("rejects duplicates, partial affiliation and invalid Owner scopes", () => {
    const row = { rowNumber: 2, cells: user };
    expect(parseAdminRows("users", [row]).items[0]).toMatchObject({
      role: "management",
      sector: ["PCMO", "OEM"],
      history_resources: null,
    });
    expect(
      parseAdminRows("users", [row, { ...row, rowNumber: 3 }]).errors[0]
        .message,
    ).toContain("重复");
    expect(
      parseAdminRows("users", [
        { rowNumber: 2, cells: [...user.slice(0, 6), "", "MKT", "默认"] },
      ]).errors[0].message,
    ).toContain("所属");
    const owner = [...user];
    owner[2] = "owner";
    owner[3] = "MKT";
    owner[4] = "PCMO,B2B";
    expect(parseAdminRows("users", [{ rowNumber: 2, cells: owner }]).items[0].sector)
      .toEqual(["PCMO", "B2B"]);
    owner[4] = "";
    expect(parseAdminRows("users", [{ rowNumber: 2, cells: owner }]).errors[0].message)
      .toContain("1至4条");
  });
  it("exports blank user template with instructions and rejects formulas", async () => {
    const bytes = await exportWorkbook("users");
    const book = new ExcelJS.Workbook();
    await book.xlsx.load(bytes);
    expect(book.getWorksheet("用户信息").rowCount).toBe(1);
    expect(book.getWorksheet("填写说明").rowCount).toBeGreaterThan(5);
    book.getWorksheet("用户信息").addRow(user);
    let result = await previewImport(await book.xlsx.writeBuffer(), "users");
    expect(result.errors).toEqual([]);
    expect(result.items).toHaveLength(1);
    book.getWorksheet("用户信息").getCell("B2").value = {
      formula: '"姓名"',
      result: "姓名",
    };
    result = await previewImport(await book.xlsx.writeBuffer(), "users");
    expect(result.errors[0]).toMatchObject({ row: 2 });
    expect(result.errors[0].message).toContain("公式");
  });
  it("roundtrips version initiatives without inventing change reasons", async () => {
    const bytes = await exportWorkbook("initiatives", {
      initiatives: [initiative],
      versionId: "202701",
    });
    const result = await previewImport(bytes, "initiatives", {
      initiatives: [initiative],
      versionId: "202701",
    });
    await expect(
      previewImport(bytes, "initiatives", {
        initiatives: [initiative],
        versionId: "202612",
      }),
    ).rejects.toThrow("规划版本");
    expect(result.items).toEqual([]);
    expect(result.errors[0].message).toContain("没有需要导入的变更");
    const book = new ExcelJS.Workbook();
    await book.xlsx.load(bytes);
    book.getWorksheet("Initiative归属").getCell("G2").value = 100001;
    const changed = await previewImport(await book.xlsx.writeBuffer(), "initiatives", {
      initiatives: [initiative], versionId: "202701",
    });
    expect(changed.errors).toEqual([]);
    expect(changed.items).toMatchObject([{ id: 5, budget: 100001, reason: "" }]);

  });
  it("runs new operations through the worker", async () => {
    const messages = [];
    vi.stubGlobal("self", { postMessage: (message) => messages.push(message) });
    try {
      await import("../src/workbench/file-import.worker");
      await self.onmessage({
        data: { kind: "admin-users", operation: "export", args: [{}] },
      });
      expect(messages[0].bytes).toBeInstanceOf(ArrayBuffer);
      const result = await previewImport(messages[0].bytes, "users");
      expect(result.errors[0].message).toContain("没有可导入");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});


it("requires management Sector grants and leaves departments empty", () => {
  const sectorOnly = [...user.slice(0, 6), "", "", ""];
  expect(parseAdminRows("users", [{ rowNumber: 2, cells: sectorOnly }]).errors).toEqual([]);
  const empty = [...user]; empty[4] = "";
  expect(parseAdminRows("users", [{ rowNumber: 2, cells: empty }]).errors[0].message).toContain("管理层");
  const department = [...user]; department[3] = "MKT";
  expect(parseAdminRows("users", [{ rowNumber: 2, cells: department }]).errors[0].message).toContain("部门");
});


it("identifies missing rows while preserving unchanged rows", async () => {
  const other = { ...initiative, id: "6", name: "缺失项目" };
  const context = { initiatives: [initiative, other], versionId: "202701" };
  const bytes = await exportWorkbook("initiatives", context);
  const book = new ExcelJS.Workbook();
  await book.xlsx.load(bytes);
  book.getWorksheet("Initiative归属").spliceRows(3, 1);
  const result = await previewImport(await book.xlsx.writeBuffer(), "initiatives", context);
  expect(result.errors).toEqual([]);
  expect(result.items).toEqual([]);
  expect(result.missing).toEqual([other]);
});
