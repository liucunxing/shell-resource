import { useEffect, useId, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { Button } from "../../components/ui/button";
import { Checkbox } from "../../components/ui/checkbox";
import { Input } from "../../components/ui/input";
import { Label } from "../../components/ui/label";
import { Popover, PopoverContent, PopoverTrigger } from "../../components/ui/popover";
import "./filter-menu.css";

export function FilterMenu({ label, options, selected = [], onChange, searchable, emptyLabel, clearLabel }) {
  const id = useId();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const contentRef = useRef(null);
  const scrollDismissedRef = useRef(false);

  useEffect(() => {
    if (!open) return undefined;
    const handleScroll = (event) => {
      if (event.target instanceof Node && contentRef.current?.contains(event.target)) return;
      scrollDismissedRef.current = true;
      setOpen(false);
      setQuery("");
    };
    document.addEventListener("scroll", handleScroll, true);
    return () => document.removeEventListener("scroll", handleScroll, true);
  }, [open]);
  const allLabel = emptyLabel || (searchable ? `全部 ${label}` : `全部${label}`);
  const search = query.trim().toLowerCase();
  const matches = search
    ? options.filter((option) => [option.label, option.scope, option.value].some(
        (text) => text?.toLowerCase().includes(search),
      ))
    : options;
  return (
    <Popover open={open} onOpenChange={(nextOpen) => {
      if (nextOpen) scrollDismissedRef.current = false;
      setOpen(nextOpen);
      if (!nextOpen) setQuery("");
    }}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="v19-filter-trigger"
          aria-label={selected.length ? `${label}，已选 ${selected.length} 项` : allLabel}
        >
          {selected.length ? `${label} · ${selected.length} 项` : allLabel}
          <ChevronDown aria-hidden="true" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        ref={contentRef}
        className="v19-filter-popover"
        aria-label={`${label}筛选`}
        onCloseAutoFocus={(event) => {
          if (scrollDismissedRef.current) {
            event.preventDefault();
            scrollDismissedRef.current = false;
          }
        }}
      >
        {searchable && (
          <Input
            type="search"
            aria-label={`搜索 ${label}`}
            placeholder={`搜索 ${label}`}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        )}
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="self-start"
          disabled={!selected.length}
          onClick={() => onChange([])}
        >
          {clearLabel || "恢复全部"}
        </Button>
        <div className="v19-filter-options">
          {matches.length ? matches.map(({ value, label: name, scope }, index) => {
            const optionId = `${id}-${index}`;
            return (
              <div className="v19-filter-option" key={value}>
                <Checkbox
                  id={optionId}
                  checked={selected.includes(value)}
                  onCheckedChange={(checked) => onChange(checked
                    ? [...selected, value]
                    : selected.filter((entry) => entry !== value))}
                />
                <Label htmlFor={optionId}>
                  <span>{name}</span>
                  {scope && <small>{scope}</small>}
                </Label>
              </div>
            );
          }) : <p className="empty">没有匹配的选项</p>}
        </div>
      </PopoverContent>
    </Popover>
  );
}

