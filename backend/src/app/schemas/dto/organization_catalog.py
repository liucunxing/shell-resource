"""Stable organization keys are stored in budgets, permissions and published snapshots."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.resource_access import RESOURCE_TYPES, default_department_resources

CatalogGroup = Literal["departments", "resources"]


class CatalogEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=80)
    enabled: bool = Field(strict=True)


class OrganizationCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    departments: list[CatalogEntry]
    resources: list[CatalogEntry]

    @model_validator(mode="after")
    def unique_names(self) -> "OrganizationCatalog":
        reserved = {
            "__proto__", "constructor", "prototype", "hasownproperty", "isprototypeof",
            "propertyisenumerable", "tostring", "tolocalestring", "valueof",
            "__definegetter__", "__definesetter__", "__lookupgetter__", "__lookupsetter__",
        }
        for group, entries in (("departments", self.departments), ("resources", self.resources)):
            used: set[str] = set()
            for entry in entries:
                key = entry.key
                names = {key.casefold(), entry.label.casefold()}
                if (key.strip() != key or entry.label.strip() != entry.label
                        or any(c in key + entry.label for c in "|,，;；、")
                        or not all(c.isprintable() for c in key + entry.label)
                        or key.casefold() in reserved):
                    raise ValueError("部门或资源大类的编码、名称无效")
                if group == "departments" and (len(key) > 32 or key.upper() != key):
                    raise ValueError("部门编码须为大写，最多 32 个字符")
                if group == "resources" and "btl" in names:
                    raise ValueError("BTL 是已有历史费用别名")
                if used & names:
                    raise ValueError("同类编码或名称重复")
                used.update(names)
        return self

    @classmethod
    def initial(cls, legacy: dict[str, set[str]]) -> "OrganizationCatalog":
        def entries(group: str, defaults: tuple[str, ...]) -> list[CatalogEntry]:
            keys = list(defaults)
            known = {key.casefold() for key in defaults}
            if group == "resources":
                known.add("btl")  # Legacy display alias for SP&A.
            for key in sorted(legacy.get(group, set())):
                if key.casefold() not in known:
                    keys.append(key)
                    known.add(key.casefold())
            return [CatalogEntry(key=key, label=key, enabled=True) for key in keys]
        return cls.model_construct(
            departments=entries("departments", tuple(default_department_resources())),
            resources=entries("resources", RESOURCE_TYPES),
        )

    def keep_removed_keys(self, previous: "OrganizationCatalog") -> "OrganizationCatalog":
        """Deleted options remain addressable in existing records and audit history."""
        merged = self.model_dump()
        for group in ("departments", "resources"):
            keys = {entry["key"] for entry in merged[group]}
            merged[group].extend(
                {**entry.model_dump(), "enabled": False}
                for entry in getattr(previous, group) if entry.key not in keys
            )
        return OrganizationCatalog.model_validate(merged)

    def allows(self, group: CatalogGroup, key: str, previous: str | None = None) -> bool:
        return key == previous or any(
            entry.enabled and entry.key == key for entry in getattr(self, group)
        )
