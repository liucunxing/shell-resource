"""One server-side decision for every historical expense entry point."""

from collections.abc import Mapping
from typing import Any

from app.core.departments import departments

RESOURCE_TYPES = ("MRD", "SP&A", "ICE Rebate", "Capex")
SECTORS = ("PCMO", "CRTO", "B2B", "OEM")

_RESOURCE_KEYS = {name.casefold(): name for name in RESOURCE_TYPES}
_RESOURCE_KEYS["btl"] = "SP&A"


def canonical_resource_key(value: str) -> str:
    return _RESOURCE_KEYS.get(value.casefold(), value)

def valid_management_sectors(value: object) -> bool:
    return (
        isinstance(value, (list, tuple)) and 1 <= len(value) <= len(SECTORS)
        and all(isinstance(item, str) and item in SECTORS for item in value)
        and len(value) == len(set(value))
    )


def default_department_resources() -> dict[str, list[str]]:
    return {"MKT": ["MRD", "SP&A"], "ICE": ["ICE Rebate", "SP&A"], "CAPEX": ["Capex"]}


def default_role_resources() -> dict[str, list[str]]:
    # Kept in the configuration DTO for backwards compatibility, never an access grant.
    return {role: [] for role in ("owner", "lead", "management", "admin")}


def configured_history_resources_by_department(
    reference: Mapping[str, Any] | None,
) -> dict[str, list[str]]:
    mapping = (reference or {}).get("historyResourcesByDepartment")
    return mapping if isinstance(mapping, dict) else {}


def historical_resource_access(
    user: object,
    department_resources: dict | None = None,
    role_resources: dict | None = None,
    *,
    reference: Mapping[str, Any] | None = None,
) -> dict:
    """Resolve expense columns within the caller's independently enforced business scope."""
    del role_resources

    def value(name: str) -> Any:
        return user.get(name) if isinstance(user, Mapping) else getattr(user, name, None)

    role = value("role")
    if role == "management":
        sectors = value("sectors") if value("sectors") is not None else value("sector")
        resources = list(RESOURCE_TYPES) if valid_management_sectors(sectors) else []
        return {"source": "authorized-sectors", "resources": resources}
    if role in {"owner", "lead"}:
        mapping = default_department_resources() | configured_history_resources_by_department(
            reference,
        )
        visible = {
            field for dep in departments(value("department")) for field in mapping.get(dep, [])
        }
        return {
            "source": "authorized-departments",
            "resources": [field for field in RESOURCE_TYPES if field in visible],
        }

    sector, department = value("affiliation_sector"), value("affiliation_department")
    # Administrators retain their affiliation-based ceiling and existing personal restrictions.
    limits = default_department_resources()
    if sector not in SECTORS or not isinstance(department, str) or not department:
        return {"source": "missing-department", "resources": []}
    ceiling = limits.get(department, [])
    mapping = department_resources if department_resources is not None else limits
    configured = mapping.get(f"{sector}|{department}", mapping.get(department, ceiling))
    resources = (
        [key for key in ceiling if key in configured]
        if isinstance(configured, (list, tuple)) else []
    )
    source = "department"
    override = value("history_resources")
    if override is not None:
        source = "user"
        resources = (
            [key for key in resources if key in override]
            if isinstance(override, (list, tuple)) else []
        )
    return {"source": source, "resources": [key for key in RESOURCE_TYPES if key in resources]}


def validate_submission_reasons(reasons: list[dict], rows: list) -> None:
    """Disabled/unknown fixed reasons cannot become a new submitted snapshot."""
    allowed = {item.get("id") for item in reasons if item.get("enabled") is True}
    for row in rows:
        reason_id = (
            row.get("reasonId") if isinstance(row, dict) else getattr(row, "reason_id", None)
        )
        if reason_id not in allowed:
            raise ValueError("预留原因已停用或不存在，请选择启用的固定原因后提交")
