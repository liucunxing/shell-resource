import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { LegendColorProvider, DepartmentLabel, resolveInitiativeColor, resolveResourceColor, resolveDepartmentColor } from "../src/workbench/LegendColors";
import { ResourceMixDonut, InitiativeContributionBar } from "../src/workbench/pages/ResourceDetailCharts";
import { BudgetDonut } from "../src/workbench/pages/BudgetDonut";
import { InitiativeChip } from "../src/workbench/pages/V19PortfolioVisuals.jsx";
import { AdminLegendColors, legendColorPayload } from "../src/workbench/pages/AdminLegendColors.jsx";
import { useWorkbench } from "../src/workbench/WorkbenchContext.jsx";

vi.mock("../src/workbench/WorkbenchContext.jsx", () => ({ useWorkbench: vi.fn() }));
const item = { id: "21", initiativeKey: "INI-004", name: "项目甲" };
const colors = { initiatives: { "INI-004": "#123456" }, resources: { MRD: "#234567" }, departments: { MKT: "#345678" } };
describe("configured legend colors", () => {
  it("follows stable Initiative keys across versions and preserves default aliases", () => {
    expect(resolveInitiativeColor(item, colors)).toBe(resolveInitiativeColor(item));
    expect(resolveInitiativeColor({ ...item, id: "99" }, colors)).toBe(resolveInitiativeColor(item));
    expect(resolveResourceColor("CAPEX")).toBe(resolveResourceColor("Capex"));
    expect(resolveResourceColor("BTL")).toBe(resolveResourceColor("SP&A"));
    expect(resolveDepartmentColor("mkt", colors)).toBe("#345678");
  });
  it("renders configured colors in shared charts and labels without leaking between providers", () => {
    const child = <><InitiativeChip item={item} name={item.name} onClick={() => {}} /><ResourceMixDonut parts={[{type:"MRD",amount:5}]} title="资源" center="5" unit="元" /><InitiativeContributionBar sources={[{id:"21", key:"INI-004", name:"甲",amount:5}]} maxAmount={5} /><DepartmentLabel name="MKT" /></>;
    const configured = renderToStaticMarkup(<LegendColorProvider colors={colors}>{child}</LegendColorProvider>);
    expect(configured).not.toContain("#123456");
    expect(configured).toContain('stroke="#234567"');
    expect(configured).toContain("#345678");
    const defaults = renderToStaticMarkup(<LegendColorProvider>{child}</LegendColorProvider>);
    expect(defaults).not.toContain("#123456");
    expect(defaults).not.toContain("#234567");
  });
  it("uses yuan with thousands separators in contribution tooltips", () => {
    const props = { sources: [{ id: "21", name: "甲", amount: 123456 }], maxAmount: 123456 };
    const yuan = renderToStaticMarkup(<LegendColorProvider><InitiativeContributionBar {...props} /></LegendColorProvider>);
    expect(yuan).toContain("123,456 元");
  });
  it("fits large yuan amounts inside donut centers", () => {
    const child = <><BudgetDonut parts={[]} center="370,992,000" caption="元 · 预算总额" /><ResourceMixDonut parts={[]} title="资源" center="370,992,000" unit="元" /></>;
    const html = renderToStaticMarkup(<LegendColorProvider>{child}</LegendColorProvider>);
    expect(html).toContain('font-size:17px');
    expect(html).toContain('textLength="80"');
  });
  it("draws separate resource arcs and a complete single-category ring", () => {
    const parts = [
      { label: "ICE Rebate", value: 50000000, color: "#ee8700", onClick: () => {} },
      { label: "MRD", value: 8000000, color: "#003c88" },
      { label: "SP&A", value: 132756700, color: "#008344" },
      { label: "Capex", value: 100000000, color: "#611962" },
    ];
    const html = renderToStaticMarkup(<BudgetDonut parts={parts} center="4" caption="个资源大类" />);
    expect((html.match(/<path /g) || [])).toHaveLength(4);
    expect(html).not.toContain("stroke-dasharray");
    expect(html).toContain('role="button"');
    const single = renderToStaticMarkup(<BudgetDonut parts={[parts[0]]} center="1" caption="个资源大类" />);
    expect(single).toContain('stroke="#ee8700"');
    expect(single).not.toContain("<path ");
  });
  it("stores only overrides; empty fields restore defaults and invalid values are rejected", () => {
    expect(legendColorPayload({initiatives:{b:"#AABBCC"}, resources:{MRD:"#abcdef"}})).toEqual({initiatives:{b:"#AABBCC"},resources:{MRD:"#ABCDEF"},departments:{}});
    expect(() => legendColorPayload({ resources: { MRD: "red" } })).toThrow();
    expect(() => legendColorPayload({ resources: { MRD: "#fff" } })).toThrow();
    expect(resolveResourceColor("MRD", {resources:{MRD:"url(https://bad)"}})).toBe("#003C88");
  });
  it("adds historical permissions beside the two catalogs while retaining stored legacy colors", () => {
    vi.mocked(useWorkbench).mockReturnValue({ state: { legendColors: colors, initiatives: [item] }, view: { initiatives: [item] }, identity: { email: "admin@example.test" }, saveConfig: vi.fn(), previewMode: false } as never);
    const html = renderToStaticMarkup(<AdminLegendColors />);
    expect(html).toContain("资源大类");
    expect(html).toContain("部门");
    expect(html).toContain("历史费用权限");
    expect(html).not.toContain('>Initiative</button>');
    expect(html).not.toContain("项目甲颜色选择");
    expect(legendColorPayload(colors).initiatives).toEqual(colors.initiatives);
  });
  it("shows the current resource name and only asks for a name when adding an entry", () => {
    vi.mocked(useWorkbench).mockReturnValue({
      state: {
        organizationCatalog: {
          departments: [{ key: "CAPEX", label: "NRD", enabled: true }],
          resources: [{ key: "MRD", label: "市场费用", enabled: true }],
        },
      },
      identity: { email: "admin@example.test" },
      saveConfig: vi.fn(),
      previewMode: false,
    } as never);
    const html = renderToStaticMarkup(<AdminLegendColors />);
    expect(html).toContain('value="市场费用"');
    expect(html).toContain("新增资源大类名称");
    expect(html).not.toContain("编码");
    expect(html).not.toContain("MRD");
  });
});
