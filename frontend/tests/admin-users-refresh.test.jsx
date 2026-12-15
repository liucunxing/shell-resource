import { beforeEach, expect, it, vi } from "vitest";

const harness = vi.hoisted(() => ({ slots: [], cursor: 0, effects: [], context: {},
  list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() }));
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
  createAdminUser: (...args) => harness.create(...args),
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
  harness.create.mockReset().mockResolvedValue({});
  harness.update.mockReset().mockResolvedValue(user);
  harness.remove.mockReset().mockResolvedValue({ items: [{id: 1}, {id: 2}], snapshot: "abc", version: { id: "202702", revision: 6 } });
});

it("creates an admin with only account details after switching from Owner", async () => {
  render(); await flush();
  find(render(), node => node.props?.children === "＋ 新增用户").props.onClick();
  const dialog = () => find(render(), node => node.props?.title === "新增人员");
  const field = name => find(dialog(), node => node.props?.["aria-label"] === name);
  field("邮箱").props.onChange({ target: { value: "new@example.test" } });
  field("姓名").props.onChange({ target: { value: "New" } });
  field("角色").props.onChange({ target: { value: "admin" } });
  expect(field("所属 Sector")).toBeFalsy();
  expect(field("所属 Department")).toBeFalsy();
  await dialog().props.onConfirm();
  expect(harness.create).toHaveBeenCalledWith({
    email: "new@example.test", display_name: "New", role: "admin", enabled: true,
    sector: [], department: [], affiliation_sector: null, affiliation_department: null,
    history_resources: null,
  });
});

it("preserves legacy metadata when editing an administrator without showing expense restrictions", async () => {
  const admin = { ...user, role: "admin", department: [], sector: [], history_resources: [] };
  harness.list.mockResolvedValue({ items: [admin], total: 1 });
  render(); await flush();
  expect(find(render(), node => node.props?.children === "全部历史费用")).toBeTruthy();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  const dialog = find(render(), node => node.props?.title === "修改人员");
  expect(find(dialog, node => node.props?.["aria-label"] === "所属 Department")).toBeFalsy();
  await dialog.props.onConfirm();
  expect(harness.update).toHaveBeenCalledWith(admin.id, expect.objectContaining({
    affiliation_sector: "B2B", affiliation_department: "MKT", history_resources: [],
  }));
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

it("allows covered sectors and disables uncovered sectors for an Owner with initiatives", async () => {
  harness.list.mockResolvedValue({
    items: [{ ...user, has_initiatives: true }], total: 1,
    lead_sectors_by_department: { MKT: ["B2B", "PCMO"] },
  });
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  const sectorButton = find(render(), node =>
    node.props?.children === "PCMO" && typeof node.props["aria-pressed"] === "boolean");
  expect(sectorButton.props.disabled).toBe(false);
  const uncovered = find(render(), node =>
    node.props?.children === "OEM" && typeof node.props["aria-pressed"] === "boolean");
  expect(uncovered.props.disabled).toBe(true);
});

it("lets an owner remove an existing uncovered sector without reselecting it", async () => {
  harness.list.mockResolvedValue({
    items: [{ ...user, sector: ["B2B", "OEM"], has_initiatives: true }], total: 1,
    lead_sectors_by_department: { MKT: ["B2B"] },
  });
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  const choice = () => find(render(), node => node.props?.children === "OEM" &&
    typeof node.props["aria-pressed"] === "boolean");
  expect(choice().props.disabled).toBe(false);
  choice().props.onClick();
  expect(choice().props.disabled).toBe(true);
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


it("loads all versions immediately and clears the list after confirmed removal", async () => {
  const person = { ...user, department: ["MKT", "ICE"], has_initiatives: true };
  harness.context.state = { planningVersion: { id: "202702", revision: 5 }, initiatives: [
    { id: "1", name: "当前项目", department: "ICE", sector: "B2B", ownerId: user.email },
  ] };
  harness.context.refresh.mockResolvedValue(true);
  harness.list.mockResolvedValue({ items: [person], total: 1,
    lead_sectors_by_department: { MKT: ["B2B"], ICE: ["B2B"] } });
  harness.update.mockRejectedValueOnce(Object.assign(new Error("不能移除仍有项目的部门（ICE）"), { status: 409 }));
  const items = [
    { id: 1, name: "当前项目", versionId: "202702", versionName: "当前", department: "ICE" },
    { id: 11, name: "旧版项目", versionId: "202701", versionName: "旧版", department: "ICE" },
  ];
  harness.remove.mockResolvedValue({ items, snapshot: "snapshot", version: { id: "202702", revision: 6 } });
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  find(render(), node => node.props?.children === "ICE" && node.props?.["aria-pressed"] === true).props.onClick();
  await find(render(), node => node.props?.title === "修改人员").props.onConfirm();
  await find(render(), node => node.props?.children === "快捷移除入口").props.onClick();
  const dialog = find(render(), node => node.props?.title === "快捷移除项目");
  expect(harness.remove).toHaveBeenLastCalledWith(user.id, expect.objectContaining({
    scope: "authorization", project_ids: [], proposed_departments: ["MKT"],
    proposed_sectors: ["B2B"], proposed_enabled: true, preview: true,
  }));
  expect(find(dialog, node => node.props?.children === "旧版项目")).toBeTruthy();
  expect(find(dialog, node => Array.isArray(node.props?.children) &&
    node.props.children.join("") === "202701 · 旧版")).toBeTruthy();
  find(dialog, node => node.props?.children === "一键移除").props.onClick();
  find(render(), node => node.props?.title === "确认移除项目").props.onClose();
  expect(harness.remove).toHaveBeenCalledTimes(1);
  find(render(), node => node.props?.children === "一键移除").props.onClick();
  await find(render(), node => node.props?.title === "确认移除项目").props.onConfirm();
  expect(harness.remove).toHaveBeenLastCalledWith(user.id, expect.objectContaining({
    scope: "authorization", preview: false, snapshot: "snapshot",
  }));
  const after = find(render(), node => node.props?.title === "快捷移除项目");
  expect(find(after, node => node.props?.children === "没有待移除的项目。")).toBeTruthy();
  expect(find(after, node => node.props?.children === "旧版项目")).toBeFalsy();
  expect(find(render(), node => node.props?.children === "快捷移除入口")).toBeFalsy();
  expect(find(render(), node => node.props?.title === "修改人员")).toBeTruthy();
});

it("displays preview failure without offering removal", async () => {
  const person = { ...user, department: ["MKT", "ICE"], has_initiatives: true };
  harness.context.state = { planningVersion: { id: "202702", revision: 5 }, initiatives: [] };
  harness.list.mockResolvedValue({ items: [person], total: 1,
    lead_sectors_by_department: { MKT: ["B2B"], ICE: ["B2B"] } });
  harness.update.mockRejectedValueOnce(Object.assign(new Error("不能移除仍有项目的部门（ICE）"), { status: 409 }));
  harness.remove.mockRejectedValueOnce(new Error("规划版本已变化，请刷新"));
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  find(render(), node => node.props?.children === "ICE" && node.props?.["aria-pressed"] === true).props.onClick();
  await find(render(), node => node.props?.title === "修改人员").props.onConfirm();
  await find(render(), node => node.props?.children === "快捷移除入口").props.onClick();
  expect(find(render(), node => node.props?.children === "规划版本已变化，请刷新")).toBeTruthy();
  expect(find(render(), node => node.props?.children === "一键移除").props.disabled).toBe(true);
});

it("previews projects outside the proposed sector and allows disabling an assigned owner", async () => {
  const person = { ...user, has_initiatives: true };
  harness.context.state = { planningVersion: { id: "202702", revision: 5 }, initiatives: [] };
  harness.list.mockResolvedValue({ items: [person], total: 1,
    lead_sectors_by_department: { MKT: ["B2B", "PCMO"] } });
  harness.update.mockRejectedValueOnce(Object.assign(
    new Error("不能移除仍有本人项目的业务线（B2B）"), { status: 409 }));
  harness.remove.mockResolvedValue({ items: [], snapshot: "snapshot", version: { id: "202702" } });
  render(); await flush();
  find(render(), node => node.props?.children === "编辑").props.onClick();
  const enabled = find(render(), node => node.props?.children?.includes?.("启用该用户"));
  expect(find(enabled, node => node.props?.checked === true).props.disabled).toBeFalsy();
  find(render(), node => node.props?.children === "PCMO" && node.props?.["aria-pressed"] === false).props.onClick();
  find(render(), node => node.props?.children === "B2B" && node.props?.["aria-pressed"] === true).props.onClick();
  await find(render(), node => node.props?.title === "修改人员").props.onConfirm();
  await find(render(), node => node.props?.children === "快捷移除入口").props.onClick();
  expect(harness.remove).toHaveBeenCalledWith(user.id, expect.objectContaining({
    scope: "authorization", proposed_departments: ["MKT"], proposed_sectors: ["PCMO"],
    proposed_enabled: true,
  }));
});
