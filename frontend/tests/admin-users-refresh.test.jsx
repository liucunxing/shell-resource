import { beforeEach, expect, it, vi } from "vitest";

const harness = vi.hoisted(() => ({ slots: [], cursor: 0, effects: [], context: {},
  list: vi.fn(), update: vi.fn(), remove: vi.fn() }));
vi.mock("react", async (original) => ({
  ...(await original()),
  useRef(initial) { return (harness.slots[harness.cursor++] ??= { current: initial }); },
  useState(initial) {
    const index = harness.cursor++;
    if (!(index in harness.slots)) harness.slots[index] = typeof initial === "function" ? initial() : initial;
    return [harness.slots[index], value => {
      harness.slots[index] = typeof value === "function" ? value(harness.slots[index]) : value;
    }];
  },
  useEffect(effect, deps) {
    const index = harness.cursor++;
    const previous = harness.slots[index];
    if (!previous || deps.some((dep, i) => !Object.is(dep, previous.deps[i]))) {
      previous?.cleanup?.();
      const slot = { deps };
      harness.slots[index] = slot;
      harness.effects.push(() => { slot.cleanup = effect(); });
    }
  },
}));
vi.mock("../src/workbench/WorkbenchContext.jsx", () => ({ useWorkbench: () => harness.context }));
vi.mock("../src/workbench/api.js", () => ({
  listAdminUsers: (...args) => harness.list(...args),
  updateAdminUser: (...args) => harness.update(...args),
  removeUserProjects: (...args) => harness.remove(...args),
}));
import { AdminUsersPanel } from "../src/workbench/pages/AdminUsersPanel.jsx";

function render() {
  harness.cursor = 0;
  const tree = AdminUsersPanel();
  for (const effect of harness.effects.splice(0)) effect();
  return tree;
}
function find(node, predicate) {
  if (Array.isArray(node)) return node.map(child => find(child, predicate)).find(Boolean);
  if (!node || typeof node !== "object") return null;
  if (predicate(node)) return node;
  return find(node.props?.children, predicate);
}
const flush = async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); };
const user = { id: 7, email: "owner@example.test", display_name: "Owner", role: "owner",
  department: ["MKT"], sector: ["B2B"], affiliation_sector: "B2B", affiliation_department: "MKT", enabled: true };
beforeEach(() => {
  harness.slots = []; harness.effects = [];
  harness.context = { identity: { role: "admin", email: "admin@example.test" }, state: { initiatives: [] }, data: {},
    roles: [], loading: false, notify: vi.fn(), refresh: vi.fn() };
  harness.list.mockReset().mockResolvedValue({ items: [user], total: 1, lead_sectors_by_department: { MKT: ["B2B"] } });
  harness.update.mockReset().mockResolvedValue(user);
  harness.remove.mockReset().mockResolvedValue({ items: [{id: 1}, {id: 2}], snapshot: "abc", version: { id: "202702", revision: 6 } });
});

it("coalesces the user list reload until the saved workspace permissions finish refreshing", async () => {
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  let finish;
  harness.context.refresh.mockImplementation(() => {
    harness.context.loading = true;
    return new Promise(resolve => { finish = () => {
      harness.context.loading = false;
      harness.context.roles = [{ email: user.email }];
      resolve(true);
    }; });
  });
  const saving = find(render(), node => node.props?.title === "修改人员").props.onConfirm();
  await flush();
  render();
  expect(harness.update).toHaveBeenCalledTimes(1);
  expect(find(render(), node => node.props?.title === "修改人员").props.saving).toBe(true);
  expect(harness.context.refresh).toHaveBeenCalledWith({ preservePage: true });
  expect(harness.list).toHaveBeenCalledTimes(1);
  expect(harness.context.notify).not.toHaveBeenCalled();
  finish(); await saving;
  const finished = render(); await flush();
  expect(find(finished, node => node.props?.title === "修改人员")).toBeFalsy();
  expect(harness.list).toHaveBeenCalledTimes(2);
  expect(harness.context.notify).toHaveBeenCalledExactlyOnceWith("人员修改成功。");
});

it("retains list errors after a refresh rather than showing a successful empty list", async () => {
  harness.context.loading = true;
  render();
  expect(harness.list).not.toHaveBeenCalled();
  harness.list.mockRejectedValueOnce(new Error("人员权限查询失败"));
  harness.context.loading = false;
  render(); await flush();
  const error = find(render(), node => Array.isArray(node.props?.children) && node.props.children.includes("人员权限查询失败"));
  expect(error).toBeTruthy();
});

it("allows a department lead with initiatives to add and remove sector selections", async () => {
  const lead = { ...user, role: "lead", sector: ["B2B", "CRTO"], has_initiatives: true };
  harness.list.mockResolvedValue({ items: [lead], total: 1 });
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  const sectorButton = (label) => find(render(), node =>
    node.props?.children === label && typeof node.props["aria-pressed"] === "boolean");
  expect(sectorButton("B2B").props.disabled).toBe(false);
  sectorButton("PCMO").props.onClick();
  sectorButton("CRTO").props.onClick();
  await find(render(), node => node.props?.title === "修改人员").props.onConfirm();
  expect(harness.update).toHaveBeenCalledWith(lead.id, expect.objectContaining({
    sector: ["B2B", "PCMO"],
  }));
});

it("keeps the sector selection locked for an Owner with initiatives", async () => {
  harness.list.mockResolvedValue({
    items: [{ ...user, has_initiatives: true }], total: 1,
    lead_sectors_by_department: { MKT: ["B2B", "PCMO"] },
  });
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  const sectorButton = find(render(), node =>
    node.props?.children === "PCMO" && typeof node.props["aria-pressed"] === "boolean");
  expect(sectorButton.props.disabled).toBe(true);
});

it("saves only changed project assignments against the version opened for editing", async () => {
  harness.context.state.planningVersion = { id: "202702", revision: 5 };
  harness.context.state.initiatives = [
    { id: "1", name: "原项目", ownerId: user.email },
    { id: "2", name: "新项目", ownerId: "other@example.test" },
  ];
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  const picker = find(render(), node => node.props?.owned instanceof Set);
  expect([...picker.props.owned]).toEqual(["1"]);
  picker.props.onChange({ 1: "", 2: true });
  await find(render(), node => node.props?.title === "修改人员").props.onConfirm();
  expect(harness.update).not.toHaveBeenCalled();
  picker.props.onChange({ 1: "other@example.test", 2: true });
  harness.context.state.planningVersion = { id: "202703", revision: 1 };
  await find(render(), node => node.props?.title === "修改人员").props.onConfirm();
  expect(harness.update).toHaveBeenCalledWith(user.id, expect.objectContaining({
    assignments: { version_id: "202702", expected_revision: 5, transfers: [
      { budget_id: 1, owner_email: "other@example.test" },
      { budget_id: 2, owner_email: user.email },
    ] },
  }));
});


it("offers scoped current-version project removal and keeps the user edit open", async () => {
  const person = { ...user, department: ["MKT", "ICE"], has_initiatives: true };
  const projects = [
    { id: "1", name: "待移除", department: "ICE", sector: "B2B", ownerId: user.email, enabled: true, workflow: {} },
    { id: "2", name: "停用项目", department: "ICE", sector: "B2B", ownerId: user.email, enabled: false, workflow: { hasSavedDraft: true } },
    { id: "3", name: "其他部门", department: "MKT", sector: "B2B", ownerId: user.email },
    { id: "4", name: "其他负责人", department: "ICE", sector: "B2B", ownerId: "other@example.test" },
  ];
  harness.context.state = { planningVersion: { id: "202702", revision: 5 }, initiatives: projects };
  harness.context.refresh.mockResolvedValue(true);
  harness.list.mockResolvedValue({ items: [person], total: 1,
    lead_sectors_by_department: { MKT: ["B2B"], ICE: ["B2B"] } });
  harness.update.mockRejectedValueOnce(Object.assign(new Error("不能移除仍有项目的部门"), { status: 409 }));
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  find(render(), node => node.props?.children === "ICE" && node.props?.["aria-pressed"] === true).props.onClick();
  await find(render(), node => node.props?.title === "修改人员").props.onConfirm();
  find(render(), node => node.props?.children === "快捷移除入口").props.onClick();
  let dialog = find(render(), node => node.props?.title === "快捷移除项目 · 202702");
  expect(find(dialog, node => node.props?.["aria-label"] === "移除 待移除")).toBeTruthy();
  expect(find(dialog, node => node.props?.["aria-label"] === "移除 停用项目")).toBeTruthy();
  expect(find(dialog, node => node.props?.["aria-label"] === "移除 其他负责人")).toBeFalsy();
  expect(find(dialog, node => node.props?.["aria-label"] === "移除 其他部门")).toBeFalsy();
  find(dialog, node => node.props?.children === "一键移除").props.onClick();
  const confirm = find(render(), node => node.props?.title === "确认移除项目");
  expect(harness.remove).not.toHaveBeenCalled();
  await confirm.props.onConfirm();
  await find(render(), node => node.props?.title === "确认移除项目").props.onConfirm();
  expect(harness.remove).toHaveBeenCalledWith(user.id, expect.objectContaining({
    version_id: "202702", expected_revision: 5, project_ids: [1, 2], departments: ["ICE"],
    preview: false, snapshot: "abc", scope: "current",
  }));
  expect(find(render(), node => node.props?.title === "修改人员")).toBeTruthy();
  expect(harness.update).toHaveBeenCalledTimes(1);
});


it("removes one project only after confirmation and reports stale-version errors", async () => {
  const person = { ...user, department: ["MKT", "ICE"], has_initiatives: true };
  harness.context.state = { planningVersion: { id: "202702", revision: 5 }, initiatives: [
    { id: "1", name: "项目一", department: "ICE", sector: "B2B", ownerId: user.email, workflow: {} },
    { id: "2", name: "项目二", department: "ICE", sector: "B2B", ownerId: user.email, workflow: {} },
  ] };
  harness.list.mockResolvedValue({ items: [person], total: 1,
    lead_sectors_by_department: { MKT: ["B2B"], ICE: ["B2B"] } });
  harness.update.mockRejectedValueOnce(Object.assign(new Error("不能移除仍有项目的部门（ICE）"), { status: 409 }));
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  find(render(), node => node.props?.children === "ICE" && node.props?.["aria-pressed"] === true).props.onClick();
  await find(render(), node => node.props?.title === "修改人员").props.onConfirm();
  find(render(), node => node.props?.children === "快捷移除入口").props.onClick();
  find(render(), node => node.props?.["aria-label"] === "移除 项目一").props.onClick();
  find(render(), node => node.props?.title === "确认移除项目").props.onClose();
  expect(harness.remove).not.toHaveBeenCalled();
  find(render(), node => node.props?.["aria-label"] === "移除 项目一").props.onClick();
  harness.remove.mockRejectedValueOnce(new Error("规划版本已变化，请刷新"));
  await find(render(), node => node.props?.title === "确认移除项目").props.onConfirm();
  expect(harness.remove).toHaveBeenCalledWith(user.id, expect.objectContaining({ project_ids: [1], preview: true }));
  expect(find(render(), node => node.props?.children === "规划版本已变化，请刷新")).toBeTruthy();
  expect(find(render(), node => node.props?.["aria-label"] === "移除 项目二")).toBeTruthy();
});


it("previews the chosen cross-version scope before allowing removal", async () => {
  const person = { ...user, department: ["MKT", "ICE"], has_initiatives: true };
  harness.context.state = { planningVersion: { id: "202702", revision: 5 }, initiatives: [
    { id: "1", name: "项目一", department: "ICE", sector: "B2B", ownerId: user.email, workflow: {} },
  ] };
  harness.context.refresh.mockResolvedValue(true);
  harness.list.mockResolvedValue({ items: [person], total: 1,
    lead_sectors_by_department: { MKT: ["B2B"], ICE: ["B2B"] } });
  harness.update.mockRejectedValueOnce(Object.assign(new Error("不能移除仍有项目的部门（ICE）"), { status: 409 }));
  harness.remove.mockResolvedValue({ snapshot: "snapshot", version: { id: "202702", revision: 6 }, items: [
    { id: 1, name: "项目一", versionId: "202702", versionName: "当前", department: "ICE", enabled: true },
    { id: 11, name: "项目一", versionId: "202701", versionName: "旧版", department: "ICE", enabled: false },
  ] });
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  find(render(), node => node.props?.children === "ICE" && node.props?.["aria-pressed"] === true).props.onClick();
  await find(render(), node => node.props?.title === "修改人员").props.onConfirm();
  find(render(), node => node.props?.children === "快捷移除入口").props.onClick();
  find(render(), node => node.props?.["aria-label"] === "移除 项目一").props.onClick();
  find(render(), node => node.props?.["aria-label"] === "移除版本范围").props.onChange({ target: { value: "department_all" } });
  await find(render(), node => node.props?.title === "确认移除项目").props.onConfirm();
  expect(harness.remove).toHaveBeenLastCalledWith(user.id, expect.objectContaining({ scope: "department_all", preview: true }));
  expect(find(render(), node => node.props?.["aria-label"] === "受影响版本项目")).toBeTruthy();
  await find(render(), node => node.props?.title === "确认移除项目").props.onConfirm();
  expect(harness.remove).toHaveBeenLastCalledWith(user.id, expect.objectContaining({
    scope: "department_all", preview: false, snapshot: "snapshot",
  }));
});

it("allows previewing other versions when the current version has no projects", async () => {
  const person = { ...user, department: ["MKT", "ICE"], has_initiatives: true };
  harness.context.state = { planningVersion: { id: "202702", revision: 5 }, initiatives: [] };
  harness.list.mockResolvedValue({ items: [person], total: 1,
    lead_sectors_by_department: { MKT: ["B2B"], ICE: ["B2B"] } });
  harness.update.mockRejectedValueOnce(Object.assign(new Error("不能移除仍有项目的部门（ICE）"), { status: 409 }));
  harness.remove.mockResolvedValue({ snapshot: "snapshot", version: { id: "202702", revision: 5 }, items: [
    { id: 11, name: "其他版本项目", versionId: "202701", versionName: "旧版", department: "ICE", enabled: true },
  ] });
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  find(render(), node => node.props?.children === "ICE" && node.props?.["aria-pressed"] === true).props.onClick();
  await find(render(), node => node.props?.title === "修改人员").props.onConfirm();
  find(render(), node => node.props?.children === "快捷移除入口").props.onClick();
  find(render(), node => node.props?.children === "预览所有版本项目").props.onClick();
  await find(render(), node => node.props?.title === "确认移除项目").props.onConfirm();
  expect(harness.remove).toHaveBeenLastCalledWith(user.id, expect.objectContaining({
    scope: "department_all", project_ids: [], preview: true,
  }));
  expect(find(render(), node => node.props?.children === "其他版本项目")).toBeTruthy();
});
