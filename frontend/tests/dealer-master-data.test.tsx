import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { DealerMasterData, groupMasterDealers } from "../src/workbench/pages/DealerMasterData";
import { detailScope } from "../src/workbench/pages/ResourceDetailDrawer";

it("keeps active businesses distinct by sector, deduplicates identities and shows empty sectors", () => {
  const dealer = { id: "A", code: "A", name: "甲", sector: "PCMO", sd: "华东", status: "active" };
  const dealers = [dealer, dealer, { ...dealer, name: "乙", sector: "CRTO" }, { ...dealer, sector: "OEM", status: "closed" }];
  const sectors = groupMasterDealers(dealers);
  expect(sectors.map(({ sector, count }) => [sector, count])).toEqual([
    ["PCMO", 1], ["CRTO", 1], ["B2B", 0], ["OEM", 0],
  ]);
  const directory = sectors.flatMap(({ groups }) => [...groups.values()].flat());
  const { rows } = detailScope(
    { type: "dealer", dealerId: "A", sector: "CRTO", directoryOnly: true },
    [{ id: "P1", name: "甲项目", sector: "PCMO", rows: [{ dealerId: "A", amount: 40 }] }],
    directory, "2025", "c3",
  );
  expect(rows).toHaveLength(1);
  expect(rows[0]).toMatchObject({ name: "乙", sector: "CRTO", amount: 0, outsideSelection: true });
  const markup = renderToStaticMarkup(<DealerMasterData items={[]} dealers={dealers} />);
  for (const { sector } of sectors) expect(markup).toContain(`aria-label="${sector} 经销商"`);
  expect(markup.match(/暂无经销商/g)).toHaveLength(2);
});
