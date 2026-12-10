import { catalogLabel, catalogOptions } from "../domain/organization-catalog";
import { SECTORS } from "../domain/sectors.js";
import { MoneyInput } from "./MoneyInput";
import { wholeMetric } from "../domain/metric-precision";
import { AlertDescription } from "@/components/ui/alert";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { Alert } from "../../components/ui/alert";
import { Card } from "../../components/ui/card";
import { Button } from "../../components/ui/button";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { Input } from "../../components/ui/input";
import {
  Table,
  TableHeader,
  TableRow,
  TableHead,
  TableBody,
  TableCell,
} from "../../components/ui/table";
import { Badge } from "../../components/ui/badge";
import { Label } from "../../components/ui/label";
import { Checkbox } from "../../components/ui/checkbox";
import { Textarea } from "../../components/ui/textarea";
import { useRef, useState } from "react";
import { AdminImportPanel } from "./AdminImportPanel.jsx";
import { useWorkbench } from "../WorkbenchContext.jsx";
import E from "../domain/engine.js";
import { PageHead } from "./OverviewPages.jsx";
import { PlanningVersionBar as VersionBar } from "./PlanningVersionBar.jsx";
import { PlanningVersionsPage } from "./PlanningVersionsPage.jsx";
import { StudioConfiguration } from "./StudioConfiguration.jsx";
import { AdminUsersPanel } from "./AdminUsersPanel.jsx";
import { WorkflowDialog } from "./WorkflowDialog.jsx";

const time = (value) => (value ? new Date(value).toLocaleString("zh-CN") : "—");
const ADMIN_META = {
  "admin-versions": [
    "VERSIONS",
    "版本与发布",
    "创建、编辑、移除、启用和停用规划版本；同时仅一个版本开放提交",
  ],
  "admin-initiatives": [
    "CATALOG",
    "本版项目配置",
    "每个版本独立维护 Initiative 清单、预算、资源大类与 Owner",
  ],
  "admin-users": [
    "USERS & ACCESS",
    "用户与权限",
    "维护登录账号、角色和 Sector / Department 数据范围",
  ],
  "admin-enums": [
    "ORGANIZATION",
    "组织与枚举",
    "维护 Sector、Department、资源大类和历史数据期间",
  ],
  "admin-thresholds": [
    "HEALTH RULES",
    "健康检查阈值",
    "配置集中度和经销商超配 / 低配的提醒阈值",
  ],
  "admin-audit": [
    "AUDIT",
    "操作审计",
    "查看版本、配置、草稿和提交的关键操作记录",
  ],
};

export function initiativePayload(row) {
  const budget = Number(row.budget);
  const issues = [
    ["name", !row.name?.trim(), "请填写 Initiative 名称"],
    ["department", !row.department, "请选择部门"],
    ["resourceType", !row.resourceType, "请选择资源大类"],
    ["ownerId", !row.ownerId?.trim(), "请选择 Owner"],
    [
      "budget",
      row.budget === "" ||
        row.budget == null ||
        !Number.isSafeInteger(budget) ||
        budget < 0,
      "预算须为非负整数元",
    ],
  ];
  const issue = issues.find(([, invalid]) => invalid);
  if (issue) {
    const error = new Error(
      `${row.name?.trim() || "新增 Initiative"}：${issue[2]}。`,
    );
    error.field = issue[0];
    throw error;
  }
  return {
    id: row.id,
    name: row.name.trim(),
    sector: row.sector,
    department: row.department,
    resourceType: row.resourceType,
    ownerId: row.ownerId.trim(),
    budget,
    enabled: row.enabled !== false,
    reason: row.reason?.trim() ?? "",
  };
}

export function initiativeDeleteStatus(item) {
  if (item._key?.startsWith("new:")) return "未开始";
  const workflow = item.workflow;
  if (workflow?.confirmed) return "已确认";
  if (workflow?.submitted) return "已提交 · 待确认";
  if (workflow?.requiresResubmission) return "待重新提交";
  if (workflow?.hasSavedDraft) return "已保存";
  if (!workflow) {
    const totals = E.totals([item]);
    if (totals.allocated || totals.otherBudget) return "已保存";
  }
  return "未开始";
}

export function InitiativesPage({
  items,
  identity,
  roles,
  apiMode,
  mutate,
  manageAdminBudget,
  notify,
  state,
  previewMode,
}) {
  const catalog = state.organizationCatalog;
  const departmentKeys = catalogOptions(catalog, "departments").map(entry => entry.key);
  const resourceKeys = catalogOptions(catalog, "resources").map(entry => entry.key);
  const fieldRefs = useRef(new Map());
  const [invalidField, setInvalidField] = useState(null);
  const [query, setQuery] = useState("");
  const [editMode, setEditMode] = useState(false);
  const [drafts, setDrafts] = useState({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [deleteTarget, setDeleteTarget] = useState(null);
  const rows = [
    ...items.map((item) => ({
      ...item,
      reason: "",
      ...drafts[item.id],
      _key: String(item.id),
    })),
    ...Object.entries(drafts)
      .filter(([key]) => key.startsWith("new:"))
      .map(([key, value]) => ({ ...value, _key: key })),
  ];
  const filtered = rows.filter((row) =>
    `${row.id || ""} ${row.name} ${row.ownerId}`
      .toLowerCase()
      .includes(query.toLowerCase()),
  );
  const edit = (row, key, value) =>
    setDrafts((old) => ({ ...old, [row._key]: { ...row, [key]: value } }));
  const owners = roles
    .filter((user) => user.role === "owner")
    .map((user) => ({
      value: user.email || user.ownerId || user.key,
      label: user.display_name || user.label || user.email || user.ownerId,
    }));
  const add = () => {
    const key = `new:${crypto.randomUUID()}`;
    setDrafts((old) => ({
      ...old,
      [key]: {
        name: "",
        sector: "PCMO",
        department: departmentKeys[0] || "",
        resourceType: resourceKeys.includes("MRD") ? "MRD" : resourceKeys[0] || "",
        ownerId: "",
        budget: 0,
        enabled: true,
        reason: "",
      },
    }));
  };
  const save = async () => {
    let pending;
    try {
      pending = Object.entries(drafts).map(([key, row]) => {
        try {
          return { key, row, payload: initiativePayload(row) };
        } catch (failure) {
          setInvalidField(`${key}:${failure.field}`);
          const input = fieldRefs.current.get(`${key}:${failure.field}`);
          input?.scrollIntoView({
            block: "center",
            inline: "center",
            behavior: "smooth",
          });
          input?.focus({ preventScroll: true });
          throw failure;
        }
      });
    } catch (failure) {
      setError(failure.message);
      return;
    }
    setBusy(true);
    setInvalidField(null);
    setError("");
    let saved = 0;
    try {
      for (const { key, row, payload } of pending) {
        if (apiMode) {
          const ok = await manageAdminBudget(
            key.startsWith("new:") ? "create" : "edit",
            row,
            payload,
          );
          if (!ok) throw Error("当前会话或版本已变化，请重新检查未保存项目。");
        } else {
          mutate((draft) =>
            key.startsWith("new:")
              ? E.applyAdminConfiguration(draft, [], identity, roles, [payload])
              : E.editAdminBudget(draft, row.id, payload, identity, roles),
          );
        }
        saved += 1;
        setDrafts((old) => {
          const next = { ...old };
          delete next[key];
          return next;
        });
      }
      setEditMode(false);
      notify(`已保存 ${wholeMetric(saved)} 个 Initiative。`);
    } catch (failure) {
      setError(
        `${saved ? `已保存 ${wholeMetric(saved)} 项；其余修改仍保留。` : ""}${failure.message}`,
      );
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    const target = deleteTarget;
    if (!target || busy || previewMode) return;
    if (target.versionId !== (state.planningVersion?.id || null) ||
        target.revision !== (state.planningVersion?.revision ?? null)) {
      setDeleteTarget(null);
      setError("规划版本已变化，请刷新后重新确认删除。");
      return;
    }
    setBusy(true);
    setError("");
    try {
      if (target.row._key.startsWith("new:")) {
        setDrafts(old => {
          const next = { ...old };
          delete next[target.row._key];
          return next;
        });
      } else if (apiMode) {
        const refreshed = await manageAdminBudget("delete", target.row, {});
        if (!refreshed) {
          setDeleteTarget(null);
          setError("删除结果未能刷新，请重新加载页面后查看。");
          return;
        }
        setDrafts(old => {
          const next = { ...old };
          delete next[target.row._key];
          return next;
        });
      } else {
        mutate(draft => E.deleteAdminBudget(draft, target.row.id, identity));
      }
      setDeleteTarget(null);
      notify("已删除项目。");
    } catch (failure) {
      setDeleteTarget(null);
      setError(failure.message || "删除失败，请重试。");
    } finally {
      setBusy(false);
    }
  };
  const choice = (row, key, values, label, group) => (
    <NativeSelect
      aria-label={`${row.name || "新增项目"} ${label}`}
      value={row[key]}
      ref={node => {
        const field = `${row._key}:${key}`;
        if (node) fieldRefs.current.set(field, node);
        else fieldRefs.current.delete(field);
      }}
      aria-invalid={invalidField === `${row._key}:${key}`}
      disabled={busy || previewMode}
      onChange={(event) => edit(row, key, event.target.value)}
    >
      {[...new Set([row[key], ...values])].map((value) => (
        <NativeSelectOption key={value} value={value}>
          {value ? (group ? catalogLabel(catalog, group, value) : value) : "请选择"}
        </NativeSelectOption>
      ))}
    </NativeSelect>
  );
  if (!editMode)
    return (
      <>
        <VersionBar />
        <Card className="panel studio-admin-panel">
          <div className="panel-header">
            <h2>{state.currentVersionId || "当前版本"} · 项目清单与预算</h2>
            <div className="actions">
              <AdminImportPanel kind="initiatives" />
              <Button
                disabled={previewMode}
                onClick={() => {
                  setEditMode(true);
                  add();
                }}
              >
                ＋ 本版新增 Initiative
              </Button>
              <Button disabled={previewMode} onClick={() => setEditMode(true)}>
                编辑
              </Button>
            </div>
          </div>
          <div className="table-scroll">
            <Table containerClassName="overflow-visible">
              <TableHeader>
                <TableRow>
                  {[
                    "Initiative",
                    "Sector",
                    "Department",
                    "Resource Type",
                    "Owner",
                    "预算（元）",
                    "本版状态",
                  ].map((label) => (
                    <TableHead key={label}>{label}</TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.map((item) => (
                  <TableRow key={item.id}>
                    <TableCell>
                      <span>{item.name}</span>
                    </TableCell>
                    <TableCell>{item.sector}</TableCell>
                    <TableCell>{catalogLabel(catalog, "departments", item.department)}</TableCell>
                    <TableCell>{catalogLabel(catalog, "resources", item.resourceType)}</TableCell>
                    <TableCell>
                      {owners.find((owner) => owner.value === item.ownerId)
                        ?.label || item.ownerId}
                    </TableCell>
                    <TableCell sortValue={item.budget}>
                      {wholeMetric(item.budget)}
                    </TableCell>
                    <TableCell>
                      <Badge
                        variant="secondary"
                        className={
                          item.enabled === false
                            ? "v19-disabled-status"
                            : "v19-enabled-status"
                        }
                      >
                        {item.enabled === false ? "本版取消" : "启用"}
                      </Badge>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </Card>
      </>
    );
  return (
    <>
      <VersionBar />
      <Card className="panel studio-admin-panel v19-inline-config">
        <div className="panel-header">
          <div>
            <h2>本版项目配置 · 编辑中</h2>
            <p>
              {wholeMetric(rows.length)} 项 · 总预算{" "}
              {wholeMetric(rows.reduce((sum, row) => sum + (Number(row.budget) || 0), 0))}{" "}
              元
            </p>
          </div>
          <div className="actions">
            <Button
              variant="outline"
              disabled={busy}
              onClick={() => {
                setDrafts({});
                setError("");
                setEditMode(false);
              }}
            >
              取消修改
            </Button>
            <Button
              variant="outline"
              disabled={busy || previewMode}
              onClick={add}
            >
              ＋ 新增 Initiative
            </Button>
            <Button
              disabled={busy || previewMode || !Object.keys(drafts).length}
              onClick={save}
            >
              {busy ? "保存中…" : "统一保存"}
            </Button>
          </div>
        </div>
        <p className="studio-table-note">
          预算单位为元。校验失败时会定位到对应字段。保存项目配置后，版本的发布与开放状态保留，修改项目需重新提交，相关部门需重新确认。
        </p>
        <div className="studio-table-toolbar">
          <Input
            type="search"
            placeholder="搜索 Initiative / Owner"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          <span>
            显示 {wholeMetric(filtered.length)} / {wholeMetric(rows.length)} 项
          </span>
        </div>
        {error && (
          <Alert variant="destructive" role="alert">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        <div className="table-scroll">
          <Table containerClassName="overflow-visible">
            <TableHeader>
              <TableRow>
                {[
                  "Initiative",
                  "Sector",
                  "部门",
                  "资源大类",
                  "Owner",
                  "预算（元）",
                  "状态",
                  "变化原因（选填）",
                  "操作",
                ].map((label) => (
                  <TableHead key={label}>{label}</TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {filtered.map((row) => (
                <TableRow key={row._key} data-dirty={!!drafts[row._key]}>
                  <TableCell>
                    <Input
                      aria-label={`${row.name || "新增项目"} Initiative 名称`}
                      ref={(node) => {
                        const key = `${row._key}:name`;
                        if (node) fieldRefs.current.set(key, node);
                        else fieldRefs.current.delete(key);
                      }}
                      aria-invalid={invalidField === `${row._key}:name`}
                      value={row.name}
                      disabled={busy || previewMode}
                      onChange={(event) =>
                        edit(row, "name", event.target.value)
                      }
                    />
                  </TableCell>
                  <TableCell>
                    {choice(
                      row,
                      "sector",
                      SECTORS,
                      "Sector",
                    )}
                  </TableCell>
                  <TableCell>
                    {choice(row, "department", departmentKeys, "部门", "departments")}
                  </TableCell>
                  <TableCell>
                    {choice(
                      row,
                      "resourceType",
                      resourceKeys,
                      "资源大类",
                      "resources",
                    )}
                  </TableCell>
                  <TableCell>
                    <NativeSelect
                      aria-label={`${row.name || "新增项目"} Owner`}
                      ref={(node) => {
                        const key = `${row._key}:ownerId`;
                        if (node) fieldRefs.current.set(key, node);
                        else fieldRefs.current.delete(key);
                      }}
                      aria-invalid={invalidField === `${row._key}:ownerId`}
                      value={row.ownerId}
                      disabled={busy || previewMode}
                      onChange={(event) =>
                        edit(row, "ownerId", event.target.value)
                      }
                    >
                      <NativeSelectOption value="">请选择</NativeSelectOption>
                      {row.ownerId &&
                        !owners.some(
                          (owner) => owner.value === row.ownerId,
                        ) && (
                          <NativeSelectOption value={row.ownerId}>
                            {row.ownerId}
                          </NativeSelectOption>
                        )}
                      {owners.map((owner) => (
                        <NativeSelectOption
                          key={owner.value}
                          value={owner.value}
                        >
                          {owner.label}
                        </NativeSelectOption>
                      ))}
                    </NativeSelect>
                  </TableCell>
                  <TableCell>
                    <MoneyInput
                      aria-label={`${row.name || "新增项目"} 预算（元）`}
                      inputRef={(node) => {
                        const key = `${row._key}:budget`;
                        if (node) fieldRefs.current.set(key, node);
                        else fieldRefs.current.delete(key);
                      }}
                      aria-invalid={invalidField === `${row._key}:budget`}
                      value={row.budget}
                      disabled={busy || previewMode}
                      onValueChange={(value) => edit(row, "budget", value)}
                    />
                  </TableCell>
                  <TableCell>
                    <NativeSelect
                      aria-label={`${row.name || "新增项目"} 状态`}
                      value={row.enabled === false ? "off" : "on"}
                      disabled={busy || previewMode}
                      onChange={(event) =>
                        edit(row, "enabled", event.target.value === "on")
                      }
                    >
                      <NativeSelectOption value="on">启用</NativeSelectOption>
                      <NativeSelectOption value="off">停用</NativeSelectOption>
                    </NativeSelect>
                  </TableCell>
                  <TableCell>
                    <Input
                      aria-label={`${row.name || "新增项目"} 变化原因`}
                      placeholder="说明此次修改原因"
                      value={row.reason}
                      maxLength={160}
                      disabled={busy || previewMode}
                      onChange={(event) =>
                        edit(row, "reason", event.target.value)
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <TooltipProvider delayDuration={100} disableHoverableContent>
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <Button type="button" variant="destructive" size="icon-sm"
                            className="rounded-full" disabled={busy || previewMode}
                            aria-label={`移除 ${row.name || "新增项目"}`}
                            onClick={() => setDeleteTarget({ row, status: initiativeDeleteStatus(row),
                              versionId: state.planningVersion?.id || null,
                              revision: state.planningVersion?.revision ?? null })}>−</Button>
                        </TooltipTrigger>
                        <TooltipContent className="bg-black text-white" side="top">移除此项目</TooltipContent>
                      </Tooltip>
                    </TooltipProvider>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
        <p className="footerhint">
          项目配置变化保留原名单和金额，不会停用版本；取消项目保留历史。
        </p>
      </Card>
      {deleteTarget && (
        <WorkflowDialog title="删除项目" busy={busy} onClose={() => setDeleteTarget(null)}
          onConfirm={remove} confirmLabel="确认删除" confirmVariant="destructive">
          <p>{deleteTarget.status === "未开始"
            ? `是否删除项目“${deleteTarget.row.name || "新增项目"}”？`
            : `当前 Initiative“${deleteTarget.row.name}”状态为${deleteTarget.status}，是否确认删除？`}</p>
        </WorkflowDialog>
      )}
    </>
  );
}

export function AuditPage({ audit }) {
  const [query, setQuery] = useState("");
  const filtered = audit.filter((row) =>
    JSON.stringify(row).toLowerCase().includes(query.toLowerCase()),
  );
  return (
    <Card className="panel studio-admin-panel gap-4 p-4">
      <div className="studio-table-toolbar">
        <span>共 {wholeMetric(filtered.length)} 条操作记录</span>
        <Input
          type="search"
          placeholder="搜索操作人 / 对象 / 动作"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
      </div>
      <div className="table-scroll">
        <Table containerClassName="overflow-visible">
          <TableHeader>
            <TableRow>
              <TableHead>时间</TableHead>
              <TableHead>操作人</TableHead>
              <TableHead>动作</TableHead>
              <TableHead>对象</TableHead>
              <TableHead>摘要</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {filtered.map((row, index) => (
              <TableRow key={row.id || index}>
                <TableCell>{time(row.at || row.createdAt)}</TableCell>
                <TableCell>
                  {typeof row.actor === "object"
                    ? row.actor?.label || row.operator || "—"
                    : row.actor || row.user || row.operator || "—"}
                </TableCell>
                <TableCell>{row.action || row.type || "—"}</TableCell>
                <TableCell>
                  {row.object ||
                    row.target ||
                    row.scope ||
                    row.initiativeId ||
                    "—"}
                </TableCell>
                <TableCell>
                  {row.detail || row.note || row.message || row.summary || "—"}
                </TableCell>
              </TableRow>
            ))}
            {!filtered.length && (
              <TableRow>
                <TableCell colSpan="5">
                  <div className="empty">暂无操作审计记录。</div>
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>
    </Card>
  );
}

export function AdminStudioPage() {
  const context = useWorkbench();
  const {
    page,
    view,
    state,
    identity,
    roles,
    apiMode,
    mutate,
    manageAdminBudget,
    notify,
  } = context;
  if (identity.role !== "admin")
    return <div className="empty">仅系统管理员可访问。</div>;
  const items = view.initiatives || [],
    meta = ADMIN_META[page] || ADMIN_META["admin-versions"];
  return (
    <>
      <PageHead eyebrow={meta[0]} title={meta[1]} />
      {page === "admin-versions" && <PlanningVersionsPage />}
      {page === "admin-initiatives" && (
        <InitiativesPage
          key={state.currentVersionId || "legacy"}
          items={items}
          state={state}
          previewMode={context.previewMode}
          identity={identity}
          roles={roles}
          apiMode={apiMode}
          mutate={mutate}
          manageAdminBudget={manageAdminBudget}
          notify={notify}
        />
      )}
      {page === "admin-users" && (
        <Card className="panel studio-admin-panel gap-4 p-4">
          <AdminUsersPanel />
        </Card>
      )}
      {page === "admin-enums" && <StudioConfiguration />}
      {page === "admin-thresholds" && <StudioConfiguration thresholds />}
      {page === "admin-audit" && <AuditPage audit={state.audit || []} />}
    </>
  );
}
