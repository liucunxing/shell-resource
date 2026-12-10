import { beforeEach, expect, it, vi } from "vitest";

const harness = vi.hoisted(() => ({ slots: [], cursor: 0 }));
vi.mock("react", async (original) => ({
  ...(await original()),
  useState(initial) {
    const index = harness.cursor++;
    if (!(index in harness.slots)) harness.slots[index] = initial;
    return [harness.slots[index], value => {
      harness.slots[index] = typeof value === "function" ? value(harness.slots[index]) : value;
    }];
  },
  useRef(initial) { const index = harness.cursor++; return harness.slots[index] ??= { current: initial }; },
}));
import { InitiativesPage, initiativeDeleteStatus } from "../src/workbench/pages/AdminStudioPage.jsx";

const item = { id: "5", name: "测试项目", sector: "PCMO", department: "MKT", resourceType: "MRD",
  ownerId: "owner@example.test", budget: 100, enabled: true, workflow: { hasSavedDraft: true } };
const props = () => ({ items: [item], identity: { role: "admin" }, roles: [], apiMode: true,
  mutate: vi.fn(), manageAdminBudget: vi.fn().mockResolvedValue(true), notify: vi.fn(),
  state: { planningVersion: { id: "202701", revision: 3 } }, previewMode: false });
function find(node, predicate) {
  if (Array.isArray(node)) return node.map(child => find(child, predicate)).find(Boolean);
  if (!node || typeof node !== "object") return null;
  return predicate(node) ? node : find(node.props?.children, predicate);
}
function render(value) { harness.cursor = 0; return InitiativesPage(value); }
beforeEach(() => { harness.slots = []; });

it.each([
  [{}, "未开始"], [{ hasSavedDraft: true }, "已保存"],
  [{ requiresResubmission: true }, "待重新提交"], [{ submitted: true }, "已提交 · 待确认"],
  [{ confirmed: true, submitted: true }, "已确认"],
])("uses the same workflow status as the initiative page", (workflow, expected) => {
  expect(initiativeDeleteStatus({ ...item, workflow })).toBe(expected);
});

it("confirms the current status, cancels without writing, and deletes only after confirmation", async () => {
  const value = props();
  find(render(value), node => node.props?.children === "编辑").props.onClick();
  let tree = render(value);
  find(tree, node => node.props?.["aria-label"] === "移除 测试项目").props.onClick();
  tree = render(value);
  let dialog = find(tree, node => node.props?.title === "删除项目");
  expect(dialog.props.children.props.children).toContain("已保存");
  dialog.props.onClose();
  expect(value.manageAdminBudget).not.toHaveBeenCalled();
  find(render(value), node => node.props?.["aria-label"] === "移除 测试项目").props.onClick();
  dialog = find(render(value), node => node.props?.title === "删除项目");
  await dialog.props.onConfirm();
  expect(value.manageAdminBudget).toHaveBeenCalledWith("delete", expect.objectContaining({ id: "5" }), {});
});

it("shows a plain confirmation for an initiative that has not started", () => {
  const value = props();
  value.items = [{ ...item, workflow: {} }];
  find(render(value), node => node.props?.children === "编辑").props.onClick();
  find(render(value), node => node.props?.["aria-label"] === "移除 测试项目").props.onClick();
  const dialog = find(render(value), node => node.props?.title === "删除项目");
  expect(dialog.props.children.props.children).toBe("是否删除项目“测试项目”？");
});


it("requires a fresh confirmation if the planning version changes", async () => {
  const value = props();
  find(render(value), node => node.props?.children === "编辑").props.onClick();
  find(render(value), node => node.props?.["aria-label"] === "移除 测试项目").props.onClick();
  value.state = { ...value.state, planningVersion: { id: "202701", revision: 4 } };
  await find(render(value), node => node.props?.title === "删除项目").props.onConfirm();
  expect(value.manageAdminBudget).not.toHaveBeenCalled();
});
