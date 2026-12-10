import { catalogOptions, catalogLabel, organizationCatalog } from "../domain/organization-catalog";
import { AdminImportPanel } from "./AdminImportPanel";
import { wholeMetric } from "../domain/metric-precision";
import { UserInitiativePicker } from "./UserInitiativePicker";
import { WorkflowDialog } from "./WorkflowDialog";
import { initiativeDeleteStatus } from "../domain/initiative-status.js";
import {
  Dialog,
  DialogContent,
  DialogBody,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "../../components/ui/dialog";
import { Alert, AlertDescription } from "../../components/ui/alert";
import { Button } from "../../components/ui/button";
import { Label } from "../../components/ui/label";
import { Input } from "../../components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "../../components/ui/native-select";
import {
  Table,
  TableHeader,
  TableRow,
  TableHead,
  TableBody,
  TableCell,
} from "../../components/ui/table";
import { Badge } from "../../components/ui/badge";
import { Checkbox } from "../../components/ui/checkbox";
import { useEffect, useRef, useState } from "react";
import E from "../domain/engine.js";
import * as api from "../api.js";
import { useWorkbench } from "../WorkbenchContext.jsx";
import { departmentExpenseLimit } from "../domain/history-permissions";
import { SECTORS } from "../domain/sectors.js";
import "./admin-users-v19.css";

const PAGE_SIZE = 20;
const HISTORY_RESOURCES = ["ICE Rebate", "MRD", "SP&A", "Capex"];
const EMPTY_FILTERS = {
  email: "",
  name: "",
  role: "",
  department: "",
  sector: "",
};
const EMPTY_USER = {
  email: "",
  display_name: "",
  role: "owner",
  department: [],
  sector: [],
  enabled: true,
  affiliation_sector: "",
  affiliation_department: "",
  history_resources: null,
};
const ROLE_LABELS = {
  owner: "Initiative Owner",
  lead: "部门负责人",
  management: "最高管理层",
  admin: "系统管理员",
};
export const userDepartmentOptions = (current, catalog) => [...new Set([
  ...catalogOptions(catalog, "departments").map(entry => entry.key), ...E.departments(current),
])];
export const departmentAfterRoleChange = (role, current, catalog) =>
  ["owner", "lead"].includes(role)
    ? E.departments(current).length
      ? E.departments(current)
      : userDepartmentOptions([], catalog).slice(0, 1)
    : [];
export const sectorAfterRoleChange = (role, current) => {
  if (!["owner", "lead", "management"].includes(role)) return [];
  return role === "owner" ? current.slice(0, 1) : current;
};
export const toggleSectorSelection = (role, current, sector) => {
  if (current.includes(sector))
    return current.filter((value) => value !== sector);
  return role === "owner" ? [sector] : [...current, sector];
};
export const ownerSectorOptions = (department, leadSectorsByDepartment = {}) =>
  E.departments(department).length
    ? SECTORS.filter((sector) =>
        E.departments(department).every((dep) =>
          (leadSectorsByDepartment[dep] || []).includes(sector),
        ),
      )
    : [];
export const hasValidAffiliation = (user, catalog) =>
  SECTORS.includes(user.affiliation_sector) &&
  organizationCatalog(catalog).departments.some(entry => entry.key === user.affiliation_department);
export const initiativesForUser = (user, items = []) =>
  items.filter(
    (item) =>
      String(item.ownerId || "")
        .trim()
        .toLowerCase() ===
      String(user.email || "")
        .trim()
        .toLowerCase(),
  );

function UserDialog({
  title,
  children,
  onClose,
  onConfirm,
  confirmLabel,
  saving,
  onDelete,
  editing,
  returnFocus,
}) {
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !saving) onClose();
      }}
    >
      <DialogContent
        size="form"
        className={editing ? "user-editor-dialog" : undefined}
        showCloseButton={false}
        aria-describedby={undefined}
        onCloseAutoFocus={(event) => {
          if (returnFocus?.isConnected) {
            event.preventDefault();
            returnFocus.focus();
          }
        }}
        onEscapeKeyDown={(event) => {
          const picker = document.activeElement?.closest(
            ".user-editor-projects details[open]",
          );
          if (picker) {
            event.preventDefault();
            picker.open = false;
            picker.querySelector("summary").focus();
          }
          if (saving) event.preventDefault();
        }}
        onPointerDownOutside={(event) => {
          if (saving) event.preventDefault();
        }}
      >
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        <DialogBody>{children}</DialogBody>
        <DialogFooter>
          {onDelete && (
            <Button
              variant="ghost"
              className="user-editor-delete"
              disabled={saving}
              onClick={onDelete}
            >
              删除用户
            </Button>
          )}
          <Button
            type="button"
            variant="outline"
            onClick={onClose}
            disabled={saving}
          >
            {onConfirm ? "取消" : "关闭"}
          </Button>
          {onConfirm && (
            <Button
              type="button"
              variant={
                confirmLabel?.includes("删除") ? "destructive" : "default"
              }
              onClick={onConfirm}
              disabled={saving}
            >
              {saving ? "处理中…" : confirmLabel}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function AdminUsersPanel() {
  const {
    state,
    roles,
    identity,
    notify,
    refresh,
    previewMode,
    startUserPreview,
    switchingPreview,
    loading: workspaceLoading,
  } = useWorkbench();
  const catalog = state.organizationCatalog;
  const departmentName = key => catalogLabel(catalog, "departments", key);
  const resourceName = key => catalogLabel(catalog, "resources", key);
  const opener = useRef(null);
  const [transfers, setTransfers] = useState({});
  const [draftFilters, setDraftFilters] = useState(EMPTY_FILTERS);
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState({ items: [], total: 0 });
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [dialog, setDialog] = useState(null);
  const [form, setForm] = useState(EMPTY_USER);
  const [formError, setFormError] = useState("");
  const [scopeConflict, setScopeConflict] = useState(false);
  const [quickOpen, setQuickOpen] = useState(false);
  const [removeConfirm, setRemoveConfirm] = useState(null);
  const [removeError, setRemoveError] = useState("");
  const [removeScope, setRemoveScope] = useState("current");
  const [removeImpact, setRemoveImpact] = useState(null);
  const [saving, setSaving] = useState(false);
  const sectorLocked = Boolean(dialog?.user?.has_initiatives && form.role !== "lead");
  const removedDepartments = E.departments(dialog?.user).filter(dep => !form.department.includes(dep));
  const blockedProjects = dialog?.user ? initiativesForUser(dialog.user, dialog.items || [])
    .filter(item => removedDepartments.includes(item.department)) : [];
  const ownerAllowedSectors = ownerSectorOptions(
    form.department,
    result.lead_sectors_by_department,
  );

  useEffect(() => {
    // A workspace refresh also reloads roles and permissions. Wait for its
    // final scope before issuing the list request, instead of fetching twice.
    if (workspaceLoading) return;
    let active = true;
    setLoading(true);
    setLoadError("");
    api
      .listAdminUsers(filters, PAGE_SIZE, offset)
      .then((data) => {
        if (active) setResult(data);
      })
      .catch((error) => {
        if (active) setLoadError(error.message || "人员列表加载失败");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [filters, offset, revision, identity?.email, roles, workspaceLoading]);

  const close = () => {
    if (!saving) {
      setDialog(null);
      setFormError("");
      setScopeConflict(false);
      setQuickOpen(false);
    }
  };
  const open = (kind, user = null) => {
    setFormError("");
    setScopeConflict(false);
    if (kind === "edit" || kind === "create")
      opener.current = globalThis.document?.activeElement;
    if (user?.has_initiatives && kind === "delete") {
      setDialog({ kind: "blocked", user });
      return;
    }
    setForm(
      user
        ? {
            email: user.email,
            display_name: user.display_name,
            role: user.role,
            department: E.departments(user),
            sector: user.sector || [],
            enabled: user.enabled,
            affiliation_sector: user.affiliation_sector || "",
            affiliation_department: user.affiliation_department || "",
            history_resources: user.history_resources ?? null,
          }
        : { ...EMPTY_USER, department: departmentAfterRoleChange("owner", [], catalog) },
    );
    setTransfers({});
    const items = state?.initiatives || [];
    setDialog({
      kind,
      user,
      version: state?.planningVersion,
      items,
      owned: new Set(
        user ? initiativesForUser(user, items).map((item) => item.id) : [],
      ),
    });
  };

  async function persist() {
    if (!dialog || saving) return;
    if (dialog.kind !== "delete") {
      const email = form.email.trim().toLowerCase();
      const displayName = form.display_name.trim();
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        setFormError("请输入有效的邮箱地址。");
        return;
      }
      if (!displayName) {
        setFormError("姓名不能为空。");
        return;
      }
      if (form.role === "admin" && !hasValidAffiliation(form, catalog)) {
        setFormError("系统管理员必须选择所属 Sector 和 Department。");
        return;
      }
      if (["owner", "lead"].includes(form.role) && !form.department.length) {
        setFormError("Owner 和部门负责人必须填写部门。");
        return;
      }
      if (form.role === "owner" && form.sector.length !== 1) {
        setFormError("Owner 必须选择一条业务线。");
        return;
      }
      if (
        form.role === "owner" &&
        !ownerAllowedSectors.includes(form.sector[0])
      ) {
        setFormError("Owner 的业务线必须在所有所选部门负责人的业务线范围内。");
        return;
      }
      if (
        form.role === "lead" &&
        !(form.sector.length >= 1 && form.sector.length <= 4)
      ) {
        setFormError("部门负责人必须选择一至四条业务线。");
        return;
      }
    }
    if (form.role === "management" && !form.sector.length && dialog.kind !== "delete") {
      setFormError("管理层必须选择一至四条业务线。");
      return;
    }
    setSaving(true);
    setFormError("");
    setScopeConflict(false);
    try {
      if (dialog.kind === "delete") {
        await api.deleteAdminUser(dialog.user.id);
      } else {
        const payload = {
          email: form.email.trim().toLowerCase(),
          display_name: form.display_name.trim(),
          role: form.role,
          department: ["owner", "lead"].includes(form.role)
            ? form.department
            : [],
          sector: ["owner", "lead", "management"].includes(form.role) ? form.sector : [],
          enabled: form.enabled,
          affiliation_sector: form.affiliation_sector || null,
          affiliation_department: form.affiliation_department || null,
          history_resources:
            form.history_resources == null
              ? null
              : form.history_resources.filter((resource) =>
                  departmentExpenseLimit(form.affiliation_department).includes(
                    resource,
                  ),
                ),
        };
        if (dialog.kind === "edit" && Object.keys(transfers).length) {
          if (Object.values(transfers).some((email) => !email))
            throw Error("请为移出的项目选择接任负责人。");
          payload.assignments = {
            version_id: dialog.version.id,
            expected_revision: dialog.version.revision,
            transfers: Object.entries(transfers).map(([id, email]) => ({
              budget_id: Number(id),
              owner_email: email === true ? payload.email : email,
            })),
          };
        }
        if (dialog.kind === "create") await api.createAdminUser(payload);
        else await api.updateAdminUser(dialog.user.id, payload);
      }
      const action = { create: "新增", edit: "修改", delete: "删除" }[
        dialog.kind
      ];
      if (dialog.kind === "delete" && result.items.length === 1 && offset > 0)
        setOffset(Math.max(0, offset - PAGE_SIZE));
      else setRevision((value) => value + 1);
      await refresh({ preservePage: true });
      setDialog(null);
      notify(`人员${action}成功。`);
    } catch (error) {
      if (
        dialog.kind === "delete" &&
        error.status === 409 &&
        error.message?.includes("Initiative")
      ) {
        setDialog({ kind: "blocked", user: dialog.user });
      } else {
        const blockedDepartment = dialog.kind === "edit" && error.status === 409 &&
          error.message?.includes("不能移除仍有项目的部门") && removedDepartments.length > 0;
        setScopeConflict(Boolean(blockedDepartment));
        const namedDepartments = error.message?.match(/部门（([^）]+)）/)?.[1]?.split("、") || removedDepartments;
        setFormError(blockedDepartment
          ? `不能移除 ${namedDepartments.map(departmentName).join("、")}，请先移除这些部门下的项目。`
          : error.message || "操作失败，请重试。");
      }
    } finally {
      setSaving(false);
    }
  }

  function chooseRemoval(items, scope = "current") {
    setRemoveScope(scope);
    setRemoveImpact(null);
    setRemoveError("");
    setRemoveConfirm(items);
  }

  async function removeProjects(items) {
    if (!dialog?.version || saving || (!items.length && removeScope !== "department_all")) return;
    if (state.planningVersion?.id !== dialog.version.id) {
      setRemoveError("当前规划版本已变化，请关闭后重新打开人员编辑。");
      return;
    }
    const ids = items.map(item => Number(item.id));
    if (ids.some(id => !Number.isSafeInteger(id) || id <= 0)) {
      setRemoveError("项目标识无效，请刷新后重试。");
      return;
    }
    setSaving(true);
    setRemoveError("");
    try {
      const response = await api.removeUserProjects(dialog.user.id, {
        version_id: dialog.version.id, expected_revision: dialog.version.revision,
        project_ids: ids, departments: removedDepartments, scope: removeScope,
        preview: !removeImpact, ...(removeImpact ? { snapshot: removeImpact.snapshot } : {}),
      });
      if (!removeImpact) {
        setRemoveImpact(response);
        return;
      }
      const removed = new Set(response.items.map(item => String(item.id)));
      setDialog(old => ({ ...old, version: { ...old.version, ...response.version },
        items: old.items.filter(item => !removed.has(String(item.id))),
        owned: new Set([...old.owned].filter(id => !removed.has(String(id)))),
      }));
      setTransfers(old => Object.fromEntries(Object.entries(old).filter(([id]) => !removed.has(String(id)))));
      setRemoveConfirm(null);
      setRemoveImpact(null);
      const refreshed = await refresh({ preservePage: true });
      if (!refreshed) setRemoveError("项目已移除，但页面刷新失败；请重新加载后继续。");
      else {
        setRevision(value => value + 1);
        notify(`已移除 ${wholeMetric(response.items.length)} 个版本项目。`);
      }
    } catch (failure) {
      setRemoveError(failure.message || "移除失败，请刷新后重试。");
      setRemoveImpact(null);
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <div className="user-list-heading">
        <h2>用户清单 · {wholeMetric(result.total)} 人</h2>
        <div className="actions">
          <AdminImportPanel kind="users" />
          <Button
            variant="default"
            type="button"
            disabled={previewMode || workspaceLoading || loading || saving}
            onClick={() => open("create")}
          >
            ＋ 新增用户
          </Button>
        </div>
      </div>
        <form
          id="admin-user-filters"
          className="user-filters"
          onSubmit={(event) => {
            event.preventDefault();
            setOffset(0);
            const name = draftFilters.department.trim().toLowerCase();
            const selected = organizationCatalog(catalog).departments.find(entry =>
              entry.key.toLowerCase() === name || entry.label.toLowerCase() === name);
            setFilters({ ...draftFilters, department: selected?.key || draftFilters.department });
          }}
        >
          <Label className="form-field">
            邮箱
            <Input
              value={draftFilters.email}
              maxLength={255}
              placeholder="模糊搜索邮箱"
              onChange={(event) =>
                setDraftFilters({ ...draftFilters, email: event.target.value })
              }
            />
          </Label>
          <Label className="form-field">
            姓名
            <Input
              value={draftFilters.name}
              maxLength={255}
              placeholder="模糊搜索姓名"
              onChange={(event) =>
                setDraftFilters({ ...draftFilters, name: event.target.value })
              }
            />
          </Label>
          <Label className="form-field">
            角色
            <NativeSelect
              value={draftFilters.role}
              onChange={(event) =>
                setDraftFilters({ ...draftFilters, role: event.target.value })
              }
            >
              <NativeSelectOption value="">全部角色</NativeSelectOption>
              {Object.entries(ROLE_LABELS).map(([value, label]) => (
                <NativeSelectOption key={value} value={value}>
                  {label}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Label>
          <Label className="form-field">
            部门
            <Input
              list="admin-user-filter-departments"
              value={draftFilters.department}
              maxLength={80}
              placeholder="全部部门"
              onChange={(event) =>
                setDraftFilters({
                  ...draftFilters,
                  department: event.target.value,
                })
              }
            />
            <datalist id="admin-user-filter-departments">
              {organizationCatalog(catalog).departments.filter(entry => entry.enabled).map(({ key, label }) => (
                <NativeSelectOption key={key} value={label} />
              ))}
            </datalist>
          </Label>
          <Label className="form-field">
            业务线
            <NativeSelect
              value={draftFilters.sector}
              onChange={(event) =>
                setDraftFilters({ ...draftFilters, sector: event.target.value })
              }
            >
              <NativeSelectOption value="">全部业务线</NativeSelectOption>
              {SECTORS.map((value) => (
                <NativeSelectOption key={value} value={value}>
                  {value}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Label>
          <div className="user-filter-actions">
            <Button variant="default" type="submit">
              搜索
            </Button>
            <Button
              variant="outline"
              type="button"
              onClick={() => {
                setDraftFilters({ ...EMPTY_FILTERS });
                setFilters({ ...EMPTY_FILTERS });
                setOffset(0);
              }}
            >
              重置
            </Button>
          </div>
        </form>
      {loadError && (
        <Alert variant="destructive" className="note-box error" role="alert">
          <AlertDescription>
            {loadError}{" "}
            <Button
              variant="outline"
              type="button"
              onClick={() => setRevision((v) => v + 1)}
            >
              重试
            </Button>
          </AlertDescription>
        </Alert>
      )}
      <div
        className={`user-list-wrap${loading ? " is-loading" : ""}`}
        aria-busy={loading}
      >
        <div className="table-scroll">
          <Table
            containerClassName="overflow-visible"
            className="contract-table v19-user-table"
          >
            <TableHeader>
              <TableRow>
                <TableHead>姓名</TableHead>
                <TableHead>登录账号</TableHead>
                <TableHead>角色</TableHead>
                <TableHead>授权范围</TableHead>
                <TableHead>状态</TableHead>
                <TableHead>操作</TableHead>
                <TableHead>所属部门</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {result.items.map((user) => (
                <TableRow key={user.id}>
                  <TableCell>{user.display_name}</TableCell>
                  <TableCell>{user.email}</TableCell>
                  <TableCell>{ROLE_LABELS[user.role] || user.role}</TableCell>
                  <TableCell>
                    {user.role === "owner"
                      ? "本人负责的 Initiative"
                      : user.role === "management"
                        ? user.sector?.length ? `${user.sector.join("、")} / 全部部门` : "业务线范围未配置"
                        : user.role === "admin"
                          ? "系统配置"
                          : (user.sector || []).flatMap((sector) =>
                              E.departments(user).map((department) => (
                                <Badge
                                  variant="outline"
                                  key={`${sector}-${department}`}
                                >
                                  {sector} / {departmentName(department)}
                                </Badge>
                              )),
                            )}
                  </TableCell>
                  <TableCell>
                    <Badge
                      variant="secondary"
                      className={`badge ${user.enabled ? "teal" : "amber"}`}
                    >
                      {user.enabled ? "启用" : "停用"}
                    </Badge>
                  </TableCell>
                  <TableCell>
                    <div className="user-row-actions">
                      <Button
                        variant="outline"
                        size="sm"
                        type="button"
                        disabled={previewMode || workspaceLoading || loading || saving}
                        onClick={() => open("edit", user)}
                      >
                        编辑
                      </Button>
                      {!previewMode &&
                        identity.role === "admin" &&
                        user.email !== identity.email && (
                          <Button
                            variant="outline"
                            size="sm"
                            type="button"
                            disabled={!user.enabled || switchingPreview}
                            title={
                              user.enabled
                                ? "按该用户权限只读查看工作台"
                                : "停用用户无法模拟查看"
                            }
                            onClick={() => startUserPreview(user)}
                          >
                            模拟进入
                          </Button>
                        )}
                    </div>
                  </TableCell>
                  <TableCell>
                    {hasValidAffiliation(user, catalog)
                      ? `${user.affiliation_sector} / ${departmentName(user.affiliation_department)}`
                      : user.role === "admin" ? "待配置" : "—"}
                    <small className="v19-user-permission-source">
                      {user.role === "management" ? "按授权业务线"
                        : ["owner", "lead"].includes(user.role) ? "按授权部门"
                        : user.history_resources == null
                        ? "沿用所属部门"
                        : `用户单独配置：${user.history_resources.map(resourceName).join("、") || "全部隐藏"}`}
                    </small>
                  </TableCell>
                </TableRow>
              ))}
              {!loading && !result.items.length && (
                <TableRow>
                  <TableCell colSpan={7}>暂无匹配人员。</TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
        {loading && (
          <div className="user-list-loading" role="status">
            正在加载人员…
          </div>
        )}
      </div>
      <p className="small-text muted">
        生产系统通过 SSO 登录，账号与 AD 对齐。模拟进入按该用户的实际权限只读查看。
      </p>
      <div className="user-list-footer">
        <span>
          共 {wholeMetric(result.total)} 人 · 第 {wholeMetric(Math.floor(offset / PAGE_SIZE) + 1)} /{" "}
          {Math.max(1, Math.ceil(result.total / PAGE_SIZE))} 页
        </span>
        <div className="actions">
          <Button
            variant="outline"
            size="sm"
            type="button"
            disabled={loading || offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
          >
            上一页
          </Button>
          <Button
            variant="outline"
            size="sm"
            type="button"
            disabled={loading || offset + PAGE_SIZE >= result.total}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            下一页
          </Button>
        </div>
      </div>
      {dialog && (
        <UserDialog
          title={
            {
              create: "新增人员",
              edit: "修改人员",
              delete: "确认删除人员",
              blocked: "无法修改或删除",
            }[dialog.kind]
          }
          onClose={close}
          onConfirm={
            ["create", "edit", "delete"].includes(dialog.kind)
              ? persist
              : undefined
          }
          confirmLabel={dialog.kind === "delete" ? "确认删除" : "保存"}
          returnFocus={opener.current}
          saving={saving}
          editing={["create", "edit"].includes(dialog.kind)}
          onDelete={
            dialog.kind === "edit" && !previewMode
              ? () => open("delete", dialog.user)
              : undefined
          }
        >
          {dialog.kind === "blocked" && (
            <Alert variant="destructive" className="note-box warn" role="alert">
              <AlertDescription>
                {dialog.user.email} 当前已有 Initiative
                预算事项，不可修改或删除。
              </AlertDescription>
            </Alert>
          )}
          {dialog.kind === "delete" && (
            <p>
              确定删除 <strong>{dialog.user.email}</strong>
              ？删除后该邮箱将无法登录工作台。
            </p>
          )}
          {["create", "edit"].includes(dialog.kind) && (
            <div className="user-editor">
              <section>
                <h3>账号信息</h3>
                <div className="user-editor-account">
                  <Label className="form-field">
                    邮箱
                    <Input
                      disabled={dialog.user?.has_initiatives}
                      type="email"
                      aria-label="邮箱"
                      maxLength={255}
                      value={form.email}
                      autoFocus
                      onChange={(event) =>
                        setForm({ ...form, email: event.target.value })
                      }
                    />
                  </Label>
                  <Label className="form-field">
                    姓名
                    <Input
                      disabled={dialog.user?.has_initiatives}
                      maxLength={255}
                      aria-label="姓名"
                      value={form.display_name}
                      onChange={(event) =>
                        setForm({ ...form, display_name: event.target.value })
                      }
                    />
                  </Label>
                  <Label className="form-field">
                    角色
                    <NativeSelect
                      disabled={dialog.user?.has_initiatives}
                      aria-label="角色"
                      value={form.role}
                      onChange={(event) => {
                        setTransfers({});
                        setForm({
                          ...form,
                          role: event.target.value,
                          department: departmentAfterRoleChange(
                            event.target.value,
                            form.department, catalog,
                          ),
                          sector: sectorAfterRoleChange(
                            event.target.value,
                            form.sector,
                          ),
                        });
                      }}
                    >
                      {Object.entries(ROLE_LABELS).map(([value, label]) => (
                        <NativeSelectOption key={value} value={value}>
                          {label}
                        </NativeSelectOption>
                      ))}
                    </NativeSelect>
                  </Label>
                  <Label className="user-enabled-field">
                    <Checkbox
                      disabled={dialog.user?.has_initiatives}
                      checked={form.enabled}
                      onCheckedChange={(checked) =>
                        setForm({ ...form, enabled: checked === true })
                      }
                    />
                    启用该用户
                  </Label>
                </div>
                {dialog.user?.has_initiatives && (
                  <Alert role="note" className="note-box">
                    <AlertDescription>
                      {sectorLocked
                        ? "已有预算事项，账号、姓名、角色、业务线和启用状态已锁定。"
                        : "已有预算事项，账号、姓名、角色和启用状态已锁定。"}
                    </AlertDescription>
                  </Alert>
                )}
              </section>
              {["owner", "lead", "management"].includes(form.role) && (
                <section>
                  <h3>业务授权</h3>
                  <div className="user-editor-pair">
                    {form.role !== "management" && <div className="form-field">
                      部门（可多选）
                      <div
                        className="sector-choice-group"
                        role="group"
                        aria-label="选择部门"
                      >
                        {userDepartmentOptions(form.department, catalog).map((value) => (
                          <Button
                            variant={
                              form.department.includes(value)
                                ? "default"
                                : "outline"
                            }
                            key={value}
                            type="button"
                            className="sector-choice"
                            aria-pressed={form.department.includes(value)}
                            onClick={() => {
                              setScopeConflict(false);
                              setFormError("");
                              const department = form.department.includes(value)
                                ? form.department.filter((dep) => dep !== value)
                                : [...form.department, value];
                              const allowed = ownerSectorOptions(
                                department,
                                result.lead_sectors_by_department,
                              );
                              setForm({
                                ...form,
                                department,
                                sector:
                                  form.role === "owner" &&
                                  !sectorLocked &&
                                  !allowed.includes(form.sector[0])
                                    ? []
                                    : form.sector,
                              });
                            }}
                          >
                            {departmentName(value)}
                          </Button>
                        ))}
                      </div>
                    </div>}
                    <div className="form-field">
                      业务线
                      <div
                        className="sector-choice-group"
                        role="group"
                        aria-label="选择业务线"
                      >
                        {SECTORS.map((value) => (
                          <Button
                            variant={
                              form.sector.includes(value)
                                ? "default"
                                : "outline"
                            }
                            key={value}
                            type="button"
                            className="sector-choice"
                            aria-pressed={form.sector.includes(value)}
                            disabled={
                              sectorLocked ||
                              (form.role === "owner" &&
                                !ownerAllowedSectors.includes(value))
                            }
                            onClick={() =>
                              setForm({
                                ...form,
                                sector: toggleSectorSelection(
                                  form.role,
                                  form.sector,
                                  value,
                                ),
                              })
                            }
                          >
                            {value}
                          </Button>
                        ))}
                      </div>
                      <small>
                        {form.role === "owner"
                          ? ownerAllowedSectors.length
                            ? `Owner 仅可选择所有所选部门负责人共同覆盖的业务线：${ownerAllowedSectors.join("、")}。`
                            : "请先为该部门配置启用的部门负责人及其业务线。"
                          : form.role === "management"
                            ? "管理层仅可查看所选业务线的全部部门；未配置时不能查看数据。"
                            : "部门负责人可选择一至四条业务线。本人负责的 Initiative 所在业务线须保留。"}
                      </small>
                    </div>
                  </div>
                  {["owner", "lead"].includes(form.role) && dialog.kind === "edit" && dialog.version && (
                    <UserInitiativePicker
                      user={dialog.user}
                      form={form}
                      version={dialog.version}
                      items={dialog.items}
                      owned={dialog.owned}
                      users={roles}
                      transfers={transfers}
                      onChange={setTransfers}
                    />
                  )}
                </section>
              )}
              {form.role === "admin" && <section>
                <h3>所属组织与历史费用</h3>
                <div className="user-editor-pair">
                  <Label className="form-field">
                    所属 Sector
                    <NativeSelect
                      required
                      aria-label="所属 Sector"
                      value={form.affiliation_sector}
                      onChange={(event) =>
                        setForm({
                          ...form,
                          affiliation_sector: event.target.value,
                        })
                      }
                    >
                      <NativeSelectOption value="">
                        请选择 Sector
                      </NativeSelectOption>
                      {SECTORS.map((value) => (
                        <NativeSelectOption key={value} value={value}>
                          {value}
                        </NativeSelectOption>
                      ))}
                    </NativeSelect>
                  </Label>
                  <Label className="form-field">
                    所属 Department
                    <NativeSelect
                      required
                      aria-label="所属 Department"
                      value={form.affiliation_department}
                      onChange={(event) =>
                        setForm({
                          ...form,
                          affiliation_department: event.target.value,
                        })
                      }
                    >
                      <NativeSelectOption value="">
                        请选择 Department
                      </NativeSelectOption>
                      {userDepartmentOptions(form.affiliation_department, catalog).map((value) => (
                        <NativeSelectOption key={value} value={value}>
                          {departmentName(value)}
                        </NativeSelectOption>
                      ))}
                    </NativeSelect>
                  </Label>
                </div>
                <div className="user-editor-fees">
                  <Label>
                    <Checkbox
                      checked={form.history_resources !== null}
                      onCheckedChange={(checked) =>
                        setForm({
                          ...form,
                          history_resources: checked === true ? [] : null,
                        })
                      }
                    />
                    为此用户收窄可见费用列
                  </Label>
                  {form.history_resources !== null && (
                    <div className="sector-choice-group">
                      {HISTORY_RESOURCES.map((resource) => (
                        <Label key={resource}>
                          <Checkbox
                            disabled={
                              !hasValidAffiliation(form, catalog) ||
                              !departmentExpenseLimit(
                                form.affiliation_department,
                              ).includes(resource)
                            }
                            checked={
                              departmentExpenseLimit(
                                form.affiliation_department,
                              ).includes(resource) &&
                              form.history_resources.includes(resource)
                            }
                            onCheckedChange={(checked) =>
                              setForm({
                                ...form,
                                history_resources:
                                  checked === true
                                    ? [...form.history_resources, resource]
                                    : form.history_resources.filter(
                                        (item) => item !== resource,
                                      ),
                              })
                            }
                          />
                          {resourceName(resource)}
                        </Label>
                      ))}
                    </div>
                  )}
                  <small>
                    勾选后仅显示选中的费用列，留空会隐藏全部明细。历史总额与
                    Yield 仍可见。
                  </small>
                </div>
              </section>}
            </div>
          )}
          {formError && (
            <Alert
              variant="destructive"
              className="note-box error"
              role="alert"
            >
              <AlertDescription>
                {formError}
                {scopeConflict && dialog.version && (
                  <> <Button variant="link" type="button" className="p-0 h-auto underline"
                    disabled={saving} onClick={() => { setRemoveError(""); setQuickOpen(true); }}>
                    快捷移除入口
                  </Button></>
                )}
              </AlertDescription>
            </Alert>
          )}
        </UserDialog>
      )}
      {quickOpen && dialog?.version && (
        <WorkflowDialog wide title={`快捷移除项目 · ${dialog.version.id}`} busy={saving}
          onClose={() => { setQuickOpen(false); setRemoveError(""); }}>
          <p>仅显示当前版本中，该人员在待移除部门下负责的项目，包含已停用项目。移除后保留历史记录。</p>
          {removeError && <Alert variant="destructive" role="alert"><AlertDescription>{removeError}</AlertDescription></Alert>}
          <div className="flex justify-end">
            <Button variant="outline" type="button" disabled={saving || !blockedProjects.length}
              onClick={() => chooseRemoval(blockedProjects)}>一键移除</Button>
            <Button variant="destructive" type="button" disabled={saving}
              onClick={() => chooseRemoval(blockedProjects, "department_all")}>预览所有版本项目</Button>
          </div>
          <Table aria-label="待移除部门的项目"><TableHeader><TableRow>
            {["Initiative", "部门", "Sector", "状态", "操作"].map(label => <TableHead key={label}>{label}</TableHead>)}
          </TableRow></TableHeader><TableBody>
            {blockedProjects.map(item => <TableRow key={item.id}>
              <TableCell>{item.name}</TableCell><TableCell>{departmentName(item.department)}</TableCell>
              <TableCell>{item.sector}</TableCell><TableCell>{initiativeDeleteStatus(item)}{item.enabled === false ? "（已停用）" : ""}</TableCell>
              <TableCell><Button type="button" variant="outline" size="sm" disabled={saving}
                aria-label={`移除 ${item.name}`} onClick={() => chooseRemoval([item])}>移除</Button></TableCell>
            </TableRow>)}
            {!blockedProjects.length && <TableRow><TableCell colSpan={5}>当前版本没有项目，可预览所有版本中的项目。</TableCell></TableRow>}
          </TableBody></Table>
        </WorkflowDialog>
      )}
      {removeConfirm && (
        <WorkflowDialog wide title="确认移除项目" busy={saving}
          onClose={() => { setRemoveConfirm(null); setRemoveImpact(null); setRemoveError(""); }}
          onConfirm={() => removeProjects(removeConfirm)}
          confirmLabel={removeImpact ? "确认移除" : "预览影响范围"}
          confirmVariant={removeImpact ? "destructive" : "default"}>
          <p>已选择 {wholeMetric(removeConfirm.length)} 个当前版本项目。请选择移除范围：</p>
          <NativeSelect aria-label="移除版本范围" value={removeScope} disabled={saving}
            onChange={event => { setRemoveScope(event.target.value); setRemoveImpact(null); }}>
            <NativeSelectOption value="current" disabled={!removeConfirm.length}>仅当前版本所选项目</NativeSelectOption>
            <NativeSelectOption value="department_all">所有版本中此人员待移除部门的全部项目</NativeSelectOption>
          </NativeSelect>
          <p>所有版本范围包括此人员在待移除部门下负责的全部项目；原有分配与历史保留。</p>
          {removeError && <Alert variant="destructive" role="alert"><AlertDescription>{removeError}</AlertDescription></Alert>}
          {removeImpact && <>
            <p>将移除以下 {wholeMetric(removeImpact.items.length)} 条版本项目，受影响部门可能需要重新确认：</p>
            <Table aria-label="受影响版本项目"><TableHeader><TableRow>
              {["版本", "Initiative", "部门", "状态"].map(label => <TableHead key={label}>{label}</TableHead>)}
            </TableRow></TableHeader><TableBody>{removeImpact.items.map(item => <TableRow key={item.id}>
              <TableCell>{item.versionId} · {item.versionName}{item.versionRemoved ? "（已移除版本）" : ""}</TableCell>
              <TableCell>{item.name}</TableCell><TableCell>{departmentName(item.department)}</TableCell>
              <TableCell>{item.status}{item.enabled ? "" : "（已停用）"}</TableCell>
            </TableRow>)}</TableBody></Table>
          </>}
        </WorkflowDialog>
      )}
    </>
  );
}
