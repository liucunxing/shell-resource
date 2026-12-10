import { beforeEach, expect, it, vi } from "vitest";
const harness = vi.hoisted(() => ({ slots: [], cursor: 0 }));
vi.mock("react", async original => ({ ...(await original()), useState(initial) {
 const index=harness.cursor++; if(!(index in harness.slots)) harness.slots[index]=typeof initial==="function"?initial():initial;
 return [harness.slots[index],value=>{harness.slots[index]=typeof value==="function"?value(harness.slots[index]):value;}];
}}));
vi.mock("../src/workbench/LegendColors", async original => ({ ...(await original()),useLegendColors:()=>({resourceColor:()=>"#003C88",initiativeColor:()=>"#003C88"}) }));
import { V19Stack } from "../src/workbench/pages/V19PortfolioVisuals.jsx";
vi.mock("../src/workbench/OrganizationLabels", () => ({
  useOrganizationLabels: () => ({ resourceName: key => key === "MRD" ? "市场资源" : key }),
}));
import { allocationColumnGroups } from "../src/workbench/domain/allocation-detail";
const items=[{id:"i",name:"Project",resourceType:"MRD",sector:"PCMO",budget:100000,rows:[{dealerId:"a",amount:60000},{dealerId:"b",amount:30000},{dealerId:"c",amount:10000}],otherBudgets:[]}];
const dealers=[
 {id:"a",name:"Dealer A",code:"001",sector:"PCMO",sd:"East",rsm:"R1",history:{c32025:2000,vol2025:10000,contract2025:20000,phasing2025:0,totalInvestment2025:1000,resources2025:{MRD:1200,"SP&A":-200}}},
 {id:"b",name:"Dealer B",code:"002",sector:"PCMO",sd:"West",rsm:"R2",history:{c32025:8000,vol2025:30000,contract2025:null,phasing2025:null,totalInvestment2025:4000,resources2025:{MRD:4000}}},
 {id:"c",name:"No history",code:"003",sector:"PCMO",sd:"North",rsm:"R3",history:{}},
];
function nodes(node){ if(Array.isArray(node))return node.flatMap(nodes); if(!node?.props)return [];return [node,...nodes(node.props.children)]; }
function text(node){ if(Array.isArray(node))return node.map(text).join("");if(node?.props)return text(node.props.children);return typeof node==="string"||typeof node==="number"?String(node):""; }
function render(props={items,dealers}){harness.cursor=0;return V19Stack(props);}
const cells=(tree,key)=>nodes(tree).filter(n=>n.props["data-column"]===key&&Object.hasOwn(n.props,"sortValue"));
const headers=tree=>nodes(tree).filter(n=>n.props["data-column"]&&Object.hasOwn(n.props,"aria-sort"));
beforeEach(()=>{harness.slots=[];});
it("shows RSM only for PCMO rows in mixed-sector views",()=>{
 const otherItems=items.map(item=>({...item,sector:"B2B"}));
 const otherDealers=dealers.map(dealer=>({...dealer,sector:"B2B"}));
 expect(headers(render({items:otherItems,dealers:otherDealers})).some(n=>n.props["data-column"]==="rsm")).toBe(false);
 harness.slots=[];
 const tree=render({items:[...items,...otherItems.map(item=>({...item,id:"other"}))],dealers:[...dealers,...otherDealers]});
 expect(headers(tree).some(n=>n.props["data-column"]==="rsm")).toBe(true);
 expect(cells(tree,"rsm").map(text)).toContain("—");
 expect(cells(tree,"rsm").map(text)).toContain("R1");
});
it("uses detail columns without support/note, plus resource mix and authorized expenses",()=>{
 const columns=headers(render()), keys=columns.map(n=>n.props["data-column"]);
 expect(text(columns.find(n=>n.props["data-column"]==="expense:MRD"))).toContain("市场资源（K$）");
 expect(keys.filter(k=>k!=="mix" && k!=="code")).toEqual(allocationColumnGroups(["MRD","SP&A"]).filter(g=>g.key!=="support").flatMap(g=>g.columns.map(c=>c[0])));
 for(const key of ["initiative","support","note","expense:Capex","expense:ICE Rebate"])expect(keys).not.toContain(key);
});
it("keeps pp bars, full-roster denominators, units, signed expenses and zero versus null",()=>{
 const tree=render();
 expect(text(headers(tree).find(n=>n.props["data-column"]==="amountShare"))).toContain("（%）");
 expect(text(headers(tree).find(n=>n.props["data-column"]==="gapC3"))).toContain("（pp）");
 expect(text(cells(tree,"amountShare")[0])).toBe("60.0");
 expect(text(cells(tree,"gapC3")[0])).toBe("+40.0");
 expect(nodes(cells(tree,"gapC3")[0]).some(n=>n.props.className==="v19-diverging")).toBe(true);
 expect(text(cells(tree,"contract")[0])).toBe("20.0");
 expect(text(cells(tree,"c3")[0])).toBe("2");
 expect(text(cells(tree,"investment")[0])).toBe("1.0");
 expect(text(cells(tree,"expense:SP&A")[0])).toBe("-0.2");
 expect(text(cells(tree,"phasing")[0])).toBe("0");
 expect(text(cells(tree,"phasing")[1])).toBe("—");
});
it.each([true, false])("shows Vol Phasing in the stack table in embedded mode %s", embedded => {
 const tree = render({items, dealers, embedded});
 expect(text(headers(tree).find(node => node.props["data-column"] === "phasing"))).toContain("Vol Phasing（%）");
 expect(cells(tree, "phasing")).toHaveLength(3);
});
it("rounds displayed volume to whole KL without changing their source",()=>{
 const history=dealers[0].history;
 const previous=history.vol2025;
 try {
  history.vol2025=498960;
  expect(text(cells(render(),"vol")[0])).toBe("499");
  expect(history.vol2025).toBe(498960);
 } finally { history.vol2025=previous; }
});
it("makes missing-history dealers searchable without changing shares",()=>{
 let tree=render();nodes(tree).find(n=>n.props["aria-label"]==="搜索叠加经销商").props.onChange({target:{value:"003"}});
 tree=render();expect(cells(tree,"name")).toHaveLength(1);expect(text(cells(tree,"name")[0])).toContain("No history");
 expect(text(cells(tree,"gapC3")[0])).toBe("—");expect(text(cells(tree,"amountShare")[0])).toBe("10.0");
 expect(text(cells(tree,"rank")[0])).toBe("");
 nodes(tree).find(n=>n.props["aria-label"]==="搜索叠加经销商").props.onChange({target:{value:""}});expect(cells(render(),"name")).toHaveLength(3);
});
it("sorts an added numeric column in both directions",()=>{
 let tree=render();const click=()=>nodes(headers(tree).find(n=>n.props["data-column"]==="c3")).find(n=>n.props.onClick).props.onClick();
 click();tree=render();expect(cells(tree,"c3").map(text)).toEqual(["2","8","—"]);
 click();tree=render();expect(cells(tree,"c3").map(text)).toEqual(["8","2","—"]);
});

it("links both ranking labels and the ranked dealers to the selected historical metric", () => {
 const props = { items, dealers: dealers.map((dealer, index) => ({
   ...dealer, history: { ...dealer.history, vol2025: [90000, 10000, null][index] },
 })) };
 let tree = render(props);
 function expectRanking(metric, codes) {
   for (const [value, direction] of [["over", "高于"], ["under", "低于"]]) {
     expect(text(nodes(tree).find(node => node.props.value === value && !node.props.onValueChange)))
       .toBe(`投资占比${direction}${metric}贡献占比TOP10`);
   }
   expect(cells(tree, "code").map(text)).toEqual([...codes, "003"]);
   expect(cells(tree, "rank").map(text)).toEqual(["Top 1", "Top 2", ""]);
 }
 function switchDirection(value) {
   nodes(tree).find(node => node.props.onValueChange && ["over", "under"].includes(node.props.value)).props.onValueChange(value);
   tree = render(props);
 }
 function switchMetric(value) {
   nodes(tree).find(node => node.props.setBasis).props.setBasis(value);
   tree = render(props);
 }
 expectRanking("C3", ["001", "002"]);
 // The selected metric takes precedence over a previous manual code sort.
 nodes(headers(tree).find(node => node.props["data-column"] === "code")).find(node => node.props.onClick).props.onClick();
 switchMetric("vol");
 expectRanking("Vol", ["002", "001"]);
 switchDirection("under");
 expectRanking("Vol", ["001", "002"]);
 switchMetric("c3");
 expectRanking("C3", ["002", "001"]);
});

it("paginates the full roster without changing ranks and marks only the top ten",()=>{
 const manyDealers=Array.from({length:25},(_,i)=>({id:`d${i}`,name:`Dealer ${String(i).padStart(2,"0")}`,code:`${i}`,sector:"PCMO",history:{c32025:i+1}}));
 const manyItems=[{id:"i",name:"Project",resourceType:"MRD",sector:"PCMO",budget:2500,rows:manyDealers.map(d=>({dealerId:d.id,amount:100})),otherBudgets:[]}];
 const props={items:manyItems,dealers:manyDealers};
 let tree=render(props);
 expect(cells(tree,"name")).toHaveLength(20);
 expect(text(tree)).toContain("筛选 25 / 25 家 · 本页 20 家");
 expect(nodes(tree).filter(n=>n.props.className==="v20-stack-rank")).toHaveLength(10);
 expect(nodes(tree).filter(n=>n.props.className==="v20-stack-top-row")).toHaveLength(10);
 expect(cells(tree,"rank").slice(9,12).map(text)).toEqual(["Top 10","11","12"]);
 expect(text(tree)).not.toContain("查看全部");
 nodes(tree).find(n=>text(n)==="下一页"&&n.props.onClick).props.onClick();
 tree=render(props); expect(cells(tree,"name")).toHaveLength(5); expect(text(tree)).toContain("2 / 2");
 expect(cells(tree,"rank").map(text)).toEqual(["21","22","23","24","25"]);
 nodes(tree).find(n=>n.props["aria-label"]==="搜索叠加经销商").props.onChange({target:{value:"Dealer 10"}});
 tree=render(props); expect(cells(tree,"rank").map(text)).toEqual(["11"]);
 nodes(tree).find(n=>n.props.value==="over"&&n.props.onValueChange).props.onValueChange("under");
 tree=render(props); expect(cells(tree,"rank").map(text)).toEqual(["15"]);
 nodes(tree).find(n=>n.props.value==="under"&&n.props.onValueChange).props.onValueChange("over");
 nodes(tree).find(n=>n.props["aria-label"]==="搜索叠加经销商").props.onChange({target:{value:"Dealer 00"}});
 tree=render(props); expect(cells(tree,"name")).toHaveLength(1); expect(text(cells(tree,"rank")[0])).toContain("Top 1"); expect(text(tree)).toContain("1 / 1");
});

it("renders and sorts dealer codes separately without changing top rankings",()=>{
 let tree=render();
 expect(text(cells(tree,"name")[0])).not.toContain("001");
 expect(cells(tree,"code").map(text)).toEqual(["001","002","003"]);
 const button=nodes(headers(tree).find(n=>n.props["data-column"]==="code")).find(n=>n.props.onClick);
 button.props.onClick(); tree=render();
 expect(cells(tree,"code").map(text)).toEqual(["001","002","003"]);
 expect(text(cells(tree,"rank")[0])).toContain("Top 1");
 button.props.onClick(); tree=render();
 expect(cells(tree,"code").map(text)).toEqual(["003","002","001"]);
 expect(text(cells(tree,"rank")[2])).toContain("Top 1");
});
