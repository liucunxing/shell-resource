import { MoneyInput } from "./MoneyInput";
import { Label } from "../../components/ui/label";
import { Input } from "../../components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "../../components/ui/native-select";
import { catalogOptions } from "../domain/organization-catalog";
import E from "../domain/engine.js";
import { SECTORS } from "../domain/sectors.js";

export const budgetSectors = SECTORS;

export function budgetForm(item, catalog) {
  const resources = catalogOptions(catalog, "resources");
  return {
    name: item?.name || "",
    sector: item?.sector || "PCMO",
    resourceType: item?.resourceType || (resources.find(entry => entry.key === "MRD") || resources[0])?.key || "",
    department: item?.department || catalogOptions(catalog, "departments")[0]?.key || "",
    ownerId: item?.ownerId || "",
    budget: item ? String(item.budget) : "",
  };
}

export function budgetPayload(form, apiMode, catalog) {
  if (!form.budget.trim()) throw Error("预算不能为空。");
  if (!budgetSectors.includes(form.sector))
    throw Error("业务线必须为 PCMO、CRTO、B2B 或 OEM。");
  return {
    name: form.name.trim(),
    sector: form.sector.trim(),
    department: form.department.trim(),
    resourceType:
      catalogOptions(catalog, "resources").map(entry => entry.key).find(
        (value) =>
          value.toLowerCase() === form.resourceType.trim().toLowerCase(),
      ) || form.resourceType.trim(),
    ownerId: apiMode ? form.ownerId.trim().toLowerCase() : form.ownerId.trim(),
    budget: Number(form.budget),
  };
}

export function AdminBudgetFields({
  value,
  onChange,
  users,
  apiMode,
  disabled,
  catalog,
}) {
  const set = (key, next) => onChange({ ...value, [key]: next });
  const owners = apiMode
    ? users.filter(
        (user) =>
          user.enabled !== false && E.hasDepartment(user, value.department),
      )
    : [1, 2].map((number) => ({ email: `${value.department}-${number}` }));
  const departments = catalogOptions(catalog, "departments", value.department);
  const resources = catalogOptions(catalog, "resources", value.resourceType);
  return (
    <fieldset disabled={disabled} style={{ border: 0, padding: 0, margin: 0 }}>
      <Label className="form-field">
        Initiative 名称
        <Input
          maxLength={255}
          value={value.name}
          onChange={(event) => set("name", event.target.value)}
        />
      </Label>
      <Label className="form-field">
        Sector
        <NativeSelect
          value={value.sector}
          onChange={(event) => set("sector", event.target.value)}
        >
          {budgetSectors.map((sector) => (
            <NativeSelectOption key={sector}>{sector}</NativeSelectOption>
          ))}
        </NativeSelect>
      </Label>
      <Label className="form-field">
        资源类型
        <NativeSelect
          value={value.resourceType}
          onChange={(event) => set("resourceType", event.target.value)}
        >
          {resources.map(({ key, label }) => (
            <NativeSelectOption key={key} value={key}>{label}</NativeSelectOption>
          ))}
        </NativeSelect>
      </Label>
      <Label className="form-field">
        部门
        <NativeSelect
          value={value.department}
          onChange={(event) =>
            onChange({ ...value, department: event.target.value, ownerId: "" })
          }
        >
          {departments.map(({ key, label }) => (
            <NativeSelectOption key={key} value={key}>
              {label}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </Label>
      <Label className="form-field">
        Owner 邮箱
        <NativeSelect
          value={apiMode ? value.ownerId.toLowerCase() : value.ownerId}
          onChange={(event) => set("ownerId", event.target.value)}
        >
          <NativeSelectOption value="">
            请选择部门内邮箱（含负责人）
          </NativeSelectOption>
          {owners.map((owner) => (
            <NativeSelectOption
              key={owner.email}
              value={apiMode ? owner.email.toLowerCase() : owner.email}
            >
              {owner.label || owner.display_name
                ? `${owner.label || owner.display_name}（${owner.email}）`
                : owner.email}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </Label>
      <Label className="form-field">
        预算金额
        <MoneyInput
          value={value.budget}
          onValueChange={(value) => set("budget", value)}
        />
      </Label>
    </fieldset>
  );
}
