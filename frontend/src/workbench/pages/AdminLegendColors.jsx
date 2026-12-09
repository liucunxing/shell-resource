import { useState } from "react";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableHeader,
  TableRow,
  TableHead,
  TableBody,
  TableCell,
} from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { organizationCatalog } from "../domain/organization-catalog.js";
import { useWorkbench } from "../WorkbenchContext.jsx";
import {
  VALID_LEGEND_COLOR,
  resolveResourceColor,
  resolveDepartmentColor,
} from "../LegendColors";
import "./admin-legend-colors.css";

export function legendColorPayload(draft) {
  const result = { ...(draft.initiatives ? { initiatives: draft.initiatives } : {}), resources: {}, departments: {} };
  for (const group of ["resources", "departments"]) {
    for (const [key, value] of Object.entries(draft[group] || {})) {
      const color = String(value).trim();
      if (!color) continue;
      if (!VALID_LEGEND_COLOR.test(color))
        throw new Error("颜色须为 # 加六位十六进制，例如 #003C88。");
      result[group][key] = color.toUpperCase();
    }
  }
  return result;
}

const groups = { resources: "资源大类", departments: "部门" };
const reservedKeys = new Set([...Object.getOwnPropertyNames(Object.prototype), "prototype"].map(key => key.toLowerCase()));

function validateRows(group, rows) {
  const used = new Set();
  for (const { key, label } of rows) {
    if (!key || !label.trim()) throw new Error(`请填写${groups[group]}编码和名称。`);
    if (reservedKeys.has(key.toLowerCase()) || (group === "resources" && [key, label.trim()].some(name => name.toUpperCase() === "BTL")))
      throw new Error(`编码“${key}”已保留，请更换编码。`);
    if (/[|,，;；、\p{Cc}]/u.test(key + label))
      throw new Error("编码和名称中不能包含逗号、分号、顿号、竖线或控制字符。");
    const tokens = new Set([key.toLowerCase(), label.trim().toLowerCase()]);
    for (const token of tokens) {
      if (used.has(token)) throw new Error(`${groups[group]}“${label}”与已有编码或名称重名，请核对已移除项。`);
      used.add(token);
    }
  }
}

function AddCatalogEntry({ group, rows, disabled, onAdd }) {
  const [key, setKey] = useState("");
  const [label, setLabel] = useState("");
  const [error, setError] = useState("");
  const title = groups[group];
  return (
    <form className="studio-inline-controls catalog-add-entry" onSubmit={event => {
      event.preventDefault();
      const code = group === "departments" ? key.trim().toUpperCase() : key.trim();
      const entry = { key: code, label: label.trim() || code, enabled: true };
      try {
        validateRows(group, [...rows, entry]);
        onAdd(entry);
        setKey("");
        setLabel("");
        setError("");
      } catch (failure) { setError(failure.message); }
    }}>
      <Label>新增{title}编码
        <Input disabled={disabled} maxLength={group === "departments" ? 32 : 64}
          value={key} onChange={event => { setKey(event.target.value); setError(""); }} />
      </Label>
      <Label>新增{title}名称
        <Input disabled={disabled} maxLength={80} placeholder="默认使用编码"
          value={label} onChange={event => { setLabel(event.target.value); setError(""); }} />
      </Label>
      <Button variant="outline" type="submit" disabled={disabled || !key.trim()}>新增{title}</Button>
      {error && <p role="alert" className="legend-color-error">{error}</p>}
    </form>
  );
}

export function AdminLegendColors() {
  const { state, saveConfig, previewMode, identity } = useWorkbench();
  const savedCatalog = organizationCatalog(state.organizationCatalog);
  const savedColors = state.legendColors || {};
  const [tab, setTab] = useState("resources");
  return <CatalogEditor key={JSON.stringify([identity?.email, savedCatalog, savedColors])}
    savedCatalog={savedCatalog} savedColors={savedColors} saveConfig={saveConfig} previewMode={previewMode}
    tab={tab} setTab={setTab} />;
}

function CatalogEditor({ savedCatalog, savedColors, saveConfig, previewMode, tab, setTab }) {
  const [catalog, setCatalog] = useState(savedCatalog);
  const [draft, setDraft] = useState(savedColors);
  const [showRemoved, setShowRemoved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const disabled = busy || previewMode;
  const updateRows = (group, rows) => {
    setCatalog(old => ({ ...old, [group]: rows }));
    setError("");
  };
  const changeRow = (group, key, patch) =>
    updateRows(group, catalog[group].map(row => row.key === key ? { ...row, ...patch } : row));
  const changeColor = (group, key, color) => {
    setError("");
    setDraft(old => ({ ...old, [group]: { ...old[group], [key]: color } }));
  };
  const remove = (group, key) => {
    if (savedCatalog[group].some(row => row.key === key)) changeRow(group, key, { enabled: false });
    else {
      updateRows(group, catalog[group].filter(row => row.key !== key));
      changeColor(group, key, savedColors[group]?.[key] || "");
    }
  };
  const catalogChanged = JSON.stringify(catalog) !== JSON.stringify(savedCatalog);
  const colorsChanged = JSON.stringify(draft) !== JSON.stringify(savedColors);
  const dirty = catalogChanged || colorsChanged;
  const save = async () => {
    setError("");
    setBusy(true);
    try {
      const payload = {};
      if (catalogChanged) {
        for (const group of Object.keys(groups)) validateRows(group, catalog[group]);
        payload.organizationCatalog = Object.fromEntries(Object.entries(catalog).map(([group, rows]) =>
          [group, rows.map(row => ({ ...row, label: row.label.trim() }))]));
      }
      if (colorsChanged) payload.legendColors = legendColorPayload(draft);
      if (!(await saveConfig(payload))) setError("配置未保存，请查看操作提示。");
    } catch (failure) {
      setError(failure.message);
    } finally { setBusy(false); }
  };
  return (
    <Card className="panel studio-admin-panel legend-color-settings">
      <div className="panel-header">
        <div>
          <h2>部门与资源大类</h2>
          <p>编码用于关联业务记录。可以修改显示名称和图例颜色，移除的选项会保留已有项目和人员的归属。</p>
        </div>
      </div>
      <Tabs value={tab} onValueChange={setTab}>
        <div className="catalog-toolbar">
          <TabsList aria-label="业务字典类别">
            {Object.entries(groups).map(([group, title]) =>
              <TabsTrigger key={group} value={group}>{title}</TabsTrigger>)}
          </TabsList>
          <Label><Checkbox checked={showRemoved} onCheckedChange={value => setShowRemoved(value === true)} />显示已移除项</Label>
        </div>
        {Object.entries(groups).map(([group, title]) => (
          <TabsContent key={group} value={group}>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>编码</TableHead>
                  <TableHead>{title}名称</TableHead>
                  <TableHead>图例颜色</TableHead>
                  <TableHead>操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {catalog[group].filter(row => showRemoved || row.enabled).map(row => {
                  const base = group === "resources" ? resolveResourceColor(row.key) : resolveDepartmentColor(row.key);
                  const value = draft[group]?.[row.key] || "";
                  const valid = !value.trim() || VALID_LEGEND_COLOR.test(value.trim());
                  const color = valid && value.trim() ? value.trim() : base;
                  return (
                    <TableRow key={row.key}>
                      <TableCell>{row.key}{!row.enabled && <small>已移除</small>}</TableCell>
                      <TableCell sortValue={row.label}>
                        <Input aria-label={`${row.key} 名称`} value={row.label} maxLength={80}
                          disabled={disabled} onChange={event => changeRow(group, row.key, { label: event.target.value })} />
                      </TableCell>
                      <TableCell>
                        <div className="legend-color-inputs">
                          <Input type="color" aria-label={`${row.key}颜色选择`} value={color} disabled={disabled}
                            onChange={event => changeColor(group, row.key, event.target.value)} />
                          <Input aria-label={`${row.key}颜色代码`} value={value} placeholder={`默认 ${base}`}
                            maxLength={7} aria-invalid={!valid} disabled={disabled}
                            onChange={event => changeColor(group, row.key, event.target.value)} />
                          <span className="legend-color-preview" style={{
                            borderColor: color, background: `color-mix(in srgb, ${color} 15%, white)`,
                          }}>{row.label}</span>
                        </div>
                      </TableCell>
                      <TableCell>
                        <div className="actions">
                          <Button variant="outline" size="sm" disabled={disabled || !value}
                            onClick={() => changeColor(group, row.key, "")}>恢复默认颜色</Button>
                          <Button variant="outline" size="sm" disabled={disabled}
                            aria-label={`${row.enabled ? "移除" : "恢复"} ${row.label}`}
                            onClick={() => row.enabled ? remove(group, row.key) : changeRow(group, row.key, { enabled: true })}>
                            {row.enabled ? "移除" : "恢复"}
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
            <AddCatalogEntry group={group} rows={catalog[group]} disabled={disabled}
              onAdd={entry => updateRows(group, [...catalog[group], entry])} />
          </TabsContent>
        ))}
      </Tabs>
      {error && <p role="alert" className="legend-color-error">{error}</p>}
      <div className="actions studio-admin-save">
        <Button variant="outline" disabled={disabled || !dirty} onClick={() => {
          setCatalog(savedCatalog); setDraft(savedColors); setError("");
        }}>取消修改</Button>
        <Button disabled={disabled || !dirty} onClick={save}>{busy ? "保存中…" : "保存配置"}</Button>
      </div>
    </Card>
  );
}
