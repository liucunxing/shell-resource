import { useMemo, useState } from "react";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";
import { Card } from "@/components/ui/card";
import { DealerDetailButton } from "../DealerDetailAccess";
import { isActiveDealer, type HistoryDealer } from "../domain/dealer-history";
import { SECTORS } from "../domain/sectors.js";
import { hasRsm } from "../domain/organization-display";
import { wholeMetric } from "../domain/metric-precision";
import { ResourceDetailDrawer, type DetailInitiative, type ResourceDetail } from "./ResourceDetailDrawer";

export function groupMasterDealers(dealers: HistoryDealer[]) {
  return SECTORS.map((sector) => {
    const unique = new Map<string, HistoryDealer>();
    for (const dealer of dealers) {
      if (dealer.sector === sector && isActiveDealer(dealer)) unique.set(String(dealer.id), dealer);
    }
    const groups = new Map<string, HistoryDealer[]>();
    for (const dealer of unique.values()) {
      const sd = dealer.sd || "未提供 SD";
      const group = groups.get(sd) || [];
      group.push(dealer);
      groups.set(sd, group);
    }
    return { sector, count: unique.size, groups };
  });
}

type Props = {
  dealers: HistoryDealer[];
  items: DetailInitiative[];
  ytdCutoffMonth?: number | null;
  budgetReasons?: { id: string; label: string }[];
};

export function DealerMasterData({ dealers, items, ytdCutoffMonth, budgetReasons }: Props) {
  const [detail, setDetail] = useState<ResourceDetail | null>(null);
  const sectors = useMemo(() => groupMasterDealers(dealers), [dealers]);
  const directory = useMemo(() => sectors.flatMap(({ groups }) => [...groups.values()].flat()), [sectors]);
  return (
    <Card className="panel studio-admin-panel">
      <div className="panel-header">
        <div>
          <h2>经销商主数据（只读）</h2>
          <p>当前范围共 {wholeMetric(directory.length)} 家 Active 经销商，展开 SD 可查看名单。</p>
        </div>
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {sectors.map(({ sector, count, groups }) => (
          <section key={sector} aria-label={sector + " 经销商"} className="min-w-0 rounded-md border">
            <h3 className="flex items-center justify-between gap-2 border-b bg-muted/50 px-3 py-2">
              {sector}<small>{wholeMetric(count)} 家</small>
            </h3>
            {count === 0 ? <p className="small-text muted p-3">暂无经销商</p> : (
              <Accordion type="multiple" className="max-h-96 overflow-y-auto px-3">
                {[...groups].map(([sd, members]) => (
                  <AccordionItem key={sd} value={sd}>
                    <AccordionTrigger className="items-center gap-2 py-2">
                      <span className="min-w-0 flex-1 break-words">{sd}</span>
                      <small>{wholeMetric(members.length)} 家</small>
                    </AccordionTrigger>
                    <AccordionContent>
                      <ul className="divide-y">
                        {members.map((dealer) => (
                          <li key={dealer.id}>
                            <DealerDetailButton
                              variant="link"
                              className="h-auto w-full flex-col items-start gap-0 whitespace-normal px-1 py-1.5 text-left"
                              onClick={() => setDetail({ type: "dealer", dealerId: String(dealer.id), sector, directoryOnly: true })}
                            >
                              <span>{dealer.name || "名称未提供"}</span>
                              <small className="text-muted-foreground">
                                {dealer.code || dealer.id}{hasRsm(sector) && dealer.rsm && ` · ${dealer.rsm}`}
                              </small>
                            </DealerDetailButton>
                          </li>
                        ))}
                      </ul>
                    </AccordionContent>
                  </AccordionItem>
                ))}
              </Accordion>
            )}
          </section>
        ))}
      </div>
      {detail && <ResourceDetailDrawer detail={detail} items={items} dealers={directory}
        ytdCutoffMonth={ytdCutoffMonth} budgetReasons={budgetReasons} onClose={() => setDetail(null)} />}
    </Card>
  );
}
