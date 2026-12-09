"""Organization catalog compatibility for existing records and new configuration writes."""

from copy import deepcopy

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.core.resource_access import historical_resource_access
from app.models.do.budget import BudgetDO
from app.models.do.workspace import UserPermissionDO
from app.schemas.dto.organization_catalog import OrganizationCatalog
from app.schemas.dto.planning import VersionInitiativeDTO, VersionInitiativesImportDTO
from app.schemas.dto.workbench import AdminConfigDTO, AdminUserDTO
from app.services.admin_service import AdminService
from test_planning_workflow import prepare, service, user


def entry(key, label=None, enabled=True):
    return {"key": key, "label": label or key, "enabled": enabled}


@pytest.mark.asyncio
async def test_catalog_rename_remove_and_reuse_across_projects_users_and_imports():
    session, planning, budgets = await prepare()
    admin = AdminService(session, planning.user)
    try:
        version_id = "202701"
        budgets[0].resource_type = "Legacy"
        session.add(UserPermissionDO(email="legacy@example.test", display_name="Existing",
                                     department=["OPS"], role="lead", sector=["PCMO"]))
        await session.commit()
        workspace = await admin.get_workspace(2027, version_id=version_id)
        state = workspace["state"]
        catalog = state["organizationCatalog"]
        assert entry("OPS") in catalog["departments"] and entry("Legacy") in catalog["resources"]
        catalog["departments"].append(entry("NEW", "新部门"))
        catalog["resources"].append(entry("New Type", "新增资源"))
        saved = await admin.update_config(AdminConfigDTO(
            expected_revision=state["configRevision"], organizationCatalog=catalog,
        ))
        lead = dict(email="new@example.test", display_name="新增负责人", role="lead",
                    department=["NEW"], affiliation_department="NEW", affiliation_sector="PCMO",
                    sector=["PCMO"])
        await admin.create_user(AdminUserDTO(**lead))
        project = dict(name="Catalog project", resourceType="New Type", department="NEW",
                       sector="PCMO", budget=500, ownerId=lead["email"])
        version = await planning.version(version_id)
        result = await planning.import_initiatives(version_id, VersionInitiativesImportDTO(
            expected_revision=version.revision, preview=False,
            items=[{**project, "reason": "测试"}],
        ))
        budget_id = int(result["items"][0]["id"])
        budget = await session.get(BudgetDO, budget_id)
        assert (budget.department, budget.resource_type) == ("NEW", "New Type")

        updated = deepcopy(catalog)
        updated["departments"][-1]["label"] = "新部门改名"
        updated["resources"].pop()
        saved = await admin.update_config(AdminConfigDTO(
            expected_revision=saved["revision"], organizationCatalog=updated,
        ))
        assert entry("New Type", "新增资源", False) in saved["organizationCatalog"]["resources"]
        owner_view = await service(session, user()).get_workspace(2027, version_id=version_id)
        assert owner_view["state"]["organizationCatalog"] == saved["organizationCatalog"]
        edit = VersionInitiativeDTO(
            **{**project, "budget": 900}, expected_revision=version.revision,
        )
        await planning.edit_initiative(version_id, budget_id, edit)
        assert budget.plan_budget_amount == 900 and budget.resource_type == "New Type"
        with pytest.raises(HTTPException) as rejected:
            await planning.edit_initiative(version_id, None, VersionInitiativeDTO(
                **{**project, "name": "Another"}, expected_revision=version.revision,
            ))
        assert rejected.value.status_code == 422
        await session.rollback()
        with pytest.raises(HTTPException) as unknown:
            await admin.create_user(AdminUserDTO(**{
                **lead, "email": "unknown@example.test", "department": ["UNKNOWN"],
            }))
        assert unknown.value.status_code == 422
        assert await session.scalar(select(UserPermissionDO).where(
            UserPermissionDO.email == "unknown@example.test")) is None
        with pytest.raises(HTTPException) as conflict:
            await admin.update_config(AdminConfigDTO(
                expected_revision=state["configRevision"], organizationCatalog=catalog,
            ))
        assert conflict.value.status_code == 409
    finally:
        await session.close()
        await session.bind.dispose()


@pytest.mark.parametrize("rows", [
    [entry("CAT", "Market"), entry("NEW", "market")],
    [entry("CAT", "Market"), entry("MARKET")],
    [entry("D|E")], [entry("constructor")], [entry("dept")],
])
def test_rejects_ambiguous_or_invalid_department_keys(rows):
    with pytest.raises(ValidationError):
        OrganizationCatalog(departments=rows, resources=[])


def test_new_department_does_not_grant_historical_expense_columns():
    identity = {"role": "admin", "affiliation_sector": "PCMO", "affiliation_department": "NEW"}
    assert historical_resource_access(identity, {"NEW": ["MRD"]}) == {
        "source": "department", "resources": [],
    }

@pytest.mark.asyncio
@pytest.mark.parametrize(("stored", "canonical"), [("CAPEX", "Capex"), ("BTL", "SP&A")])
async def test_edit_and_import_retain_archived_resource_alias(stored, canonical):
    session, planning, budgets = await prepare()
    try:
        budget = budgets[0]
        budget.resource_type = stored
        await session.commit()
        admin = AdminService(session, planning.user)
        catalog = (await admin.locked_catalog()).model_dump()
        for resource in catalog["resources"]:
            if resource["key"] == canonical:
                resource["enabled"] = False
        config = await admin.repository.config()
        await admin.update_config(AdminConfigDTO(
            expected_revision=config.revision, organizationCatalog=catalog,
        ))
        version_id = budget.planning_version_id
        version = await planning.version(version_id)
        project = dict(name=budget.initiative_name, ownerId=budget.owner_email,
                       department=budget.department, sector=budget.sector, budget=220)
        command = VersionInitiativeDTO(
            **project, resourceType=stored, expected_revision=version.revision,
        )
        assert command.resourceType == canonical
        await planning.edit_initiative(version_id, budget.id, command)
        assert budget.resource_type == stored and budget.plan_budget_amount == 220
        await planning.import_initiatives(version_id, VersionInitiativesImportDTO(
            expected_revision=version.revision, preview=False, items=[
                {**project, "id": budget.id, "resourceType": canonical, "budget": 230,
                 "reason": "更新金额"},
            ],
        ))
        assert budget.resource_type == stored and budget.plan_budget_amount == 230
        with pytest.raises(HTTPException) as rejected:
            await planning.import_initiatives(version_id, VersionInitiativesImportDTO(
                expected_revision=version.revision, preview=False, items=[
                    {**project, "name": "新增绑定", "resourceType": stored, "reason": "新增"},
                ],
            ))
        assert rejected.value.status_code == 422
    finally:
        await session.close()
        await session.bind.dispose()
