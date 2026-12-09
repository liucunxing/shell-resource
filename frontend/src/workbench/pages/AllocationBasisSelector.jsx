import { useId, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

export function AllocationBasisSelector({ sector, dimension, values, options, oilOptions, loading, error, onDimensionChange, onValuesChange }) {
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(dimension === "total" ? "" : dimension);
  const [search, setSearch] = useState("");
  const id = useId();
  const items = [
    { value: "total", label: "Total" },
    ...(["PCMO", "CRTO"].includes(sector) ? [{ value: "oil_level", label: "oil_level" }] : []),
    ...(["PCMO", "CRTO", "B2B"].includes(sector) ? [{ value: "dpf1", label: "dpf1" }] : []),
  ];
  const selectedLabel = dimension === "total" ? "Total" : dimension === "oil_level"
    ? `oil_level${values.length ? ` / ${values[0]}` : " / 请选择"}`
    : `dpf1${values.length ? ` / 已选 ${values.length} 项` : " / 请选择"}`;
  const filtered = options.filter((value) => value.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  const chooseDimension = (value) => {
    setSearch("");
    if (value === "total") {
      onDimensionChange(value);
      setExpanded("");
      setOpen(false);
      return;
    }
    if (dimension !== value) onDimensionChange(value);
    setExpanded(value);
  };
  return <div className="v19-product-basis">
    <span id={`${id}-label`}>拆分层级</span>
    <Popover open={open} onOpenChange={(next) => { setOpen(next); if (!next) setSearch(""); }}>
      <PopoverTrigger asChild>
        <Button type="button" variant="outline" className="v19-basis-trigger" aria-label={`拆分层级：${selectedLabel}`} aria-labelledby={`${id}-label ${id}-value`}>
          <span id={`${id}-value`}>{selectedLabel}</span><ChevronDown aria-hidden="true" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="v19-basis-popover" align="start" aria-label="选择拆分层级">
        <div className="v19-basis-levels" aria-label="拆分层级选项">
          {items.map((item) => <Button key={item.value} type="button" variant="ghost" className={expanded === item.value ? "is-expanded" : ""} aria-pressed={dimension === item.value} onClick={() => chooseDimension(item.value)}>
            {item.label}{item.value !== "total" && <ChevronRight aria-hidden="true" />}
          </Button>)}
        </div>
        {expanded && <div className={`v19-basis-options${expanded === "oil_level" ? " v19-basis-options-oil" : ""}`} aria-label={`${expanded}选项`}>
          {expanded === "dpf1" && <Input type="search" aria-label="搜索 dpf1" placeholder="搜索 dpf1" value={search} onChange={(event) => setSearch(event.target.value)} />}
          {error ? <p role="alert">{error}</p> : loading ? <p role="status">正在加载产品层级数据…</p> : expanded === "oil_level" ? (
            oilOptions.length ? oilOptions.map((value) => <Button key={value} type="button" variant="ghost" aria-pressed={dimension === "oil_level" && values.includes(value)} onClick={() => { onValuesChange([value]); setOpen(false); }}>{value}</Button>) : <p>暂无可用的 oil_level</p>
          ) : <div className="v19-basis-option-list">
              {filtered.length ? filtered.map((value, index) => <div className="v19-basis-option" key={value}>
                <Checkbox id={`${id}-${index}`} checked={dimension === "dpf1" && values.includes(value)} onCheckedChange={(checked) => onValuesChange(checked === true ? [...values, value] : values.filter((entry) => entry !== value))} />
                <Label htmlFor={`${id}-${index}`}>{value}</Label>
              </div>) : <p>当前名单没有符合条件的 dpf1</p>}
            </div>}
        </div>}
      </PopoverContent>
    </Popover>
  </div>;
}
