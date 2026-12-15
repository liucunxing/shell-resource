"""Current permission matrix for drafts, submitted snapshots and historical metrics."""

from dataclasses import replace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.dependencies.workbench_user import WorkbenchUser
from app.models.do.distributor_history import distributor_sellin_resource_history
from app.models.do.workspace import BudgetChangeLogDO
from app.schemas.dto.workbench import AdminConfigDTO, InitiativeDraftUpdateDTO, PublishDTO
from app.services.admin_service import AdminService
from app.services.workspace_service import WorkspaceService
from test_workspace import _owner, _session, _workspace_service


def user(role, department=()):
    return WorkbenchUser(f"{role}@example.com", role, department, role, ("PCMO",),
                         affiliation_sector="PCMO", affiliation_department="MKT")


async def published_then_changed(session):
    owner = _workspace_service(session, _owner())
    await owner.save_draft(
        1,
        InitiativeDraftUpdateDTO(
            expected_revision=0,
            rows=[{"dealerId": "d1", "amount": 90, "note": "published"}],
            otherBudgets=[{"reasonId": "misc", "amount": 10, "note": "published other"}],
        ),
    )
    await owner.publish(1, PublishDTO(expected_revision=1))
    await owner.save_draft(
        1,
        InitiativeDraftUpdateDTO(
            expected_revision=1,
            rows=[{"dealerId": "d2", "amount": 100, "note": "draft secret"}],
        ),
    )


@pytest.mark.asyncio
async def test_admin_reads_drafts_versions_and_all_logs_but_cannot_write():
    session = await _session()
    try:
        await published_then_changed(session)
        admin = WorkspaceService(session, user("admin"))
        workspace = await admin.get_workspace(2027)
        assert workspace["state"]["dataBasis"] == "draft"
        assert workspace["state"]["initiatives"][0]["rows"][0]["note"] == "draft secret"
        assert {log["operation"] for log in workspace["state"]["audit"]} >= {
            "DRAFT_SAVE",
            "PUBLISH",
        }
        assert (await admin.publications(1))[0]["initiative"]["rows"][0]["amount"] == 90
        assert (await admin.get_draft(1))["revision"] == 2
        for operation in [
            admin.save_draft(1, InitiativeDraftUpdateDTO(expected_revision=2)),
            admin.publish(1, PublishDTO(expected_revision=2)),
        ]:
            with pytest.raises(HTTPException) as error:
                await operation
            assert error.value.status_code == 403
    finally:
        await session.close()
        await session.bind.dispose()


@pytest.mark.asyncio
async def test_authorized_department_union_controls_expenses_without_expanding_business_scope():
    session = await _session()
    try:
        admin = AdminService(session, user("admin"))
        result = await admin.update_config(
            AdminConfigDTO(
                expected_revision=0,
                departmentResources={"MKT": ["MRD"], "ICE": ["SP&A"], "NRD": ["Capex"]},
            )
        )
        assert result["departmentResources"]["ICE"] == ["SP&A"]
        for role in ("owner", "lead"):
            ws = await WorkspaceService(session, user(role, ("MKT", "ICE"))).get_workspace(2027)
            assert {row["id"] for row in ws["data"]["dealers"]} == {"d1", "d2"}
            for row in ws["data"]["dealers"]:
                assert set(row["history"]["resources2025"]) == {"MRD", "SP&A", "ICE Rebate"}
                assert row["history"]["restrictedResources2025"] == ["Capex"]
                assert "yield" in row["history"]
                assert "totalInvestment2025" in row["history"]
        missing = replace(user("admin"), affiliation_department=None, affiliation_sector=None,
                          sectors=(), history_resources=())
        ws = await WorkspaceService(session, missing).get_workspace(2027)
        expected = {"MRD", "SP&A", "ICE Rebate", "Capex"}
        assert set(ws["identity"]["historyExpenseResources"]) == expected
        assert {row["id"] for row in ws["data"]["dealers"]} == {"d1", "d2", "d3"}
        for row in ws["data"]["dealers"]:
            assert set(row["history"]["resources2025"]) == expected
            assert set(row["history"]["resources2026Ytd"]) == expected
        with pytest.raises(HTTPException) as error:
            await AdminService(session, user("lead", ("MKT",))).update_config(
                AdminConfigDTO(expected_revision=1, departmentResources={})
            )
        assert error.value.status_code == 403
    finally:
        await session.close()
        await session.bind.dispose()


@pytest.mark.asyncio
async def test_department_history_permissions_apply_to_both_years_and_refresh_identity():
    session = await _session()
    try:
        history_table = distributor_sellin_resource_history
        await session.execute(history_table.update().values(
            mrd_2025=100, btl_2025=200, reb_2025=300, capex_2025=400, c3_2025=500,
            mrd_2026=10, btl_2026=20, reb_2026=30, capex_2026=40,
        ))
        await session.commit()
        owner = WorkspaceService(session, user("owner", ("MKT", "ICE")))
        lead = WorkspaceService(session, user("lead", ("MKT", "ICE")))
        assert (await owner.identity())["historyExpenseResources"] == ["MRD", "SP&A", "ICE Rebate"]

        admin = AdminService(session, user("admin"))
        grants = {"MKT": ["Capex"], "ICE": []}
        await admin.update_config(AdminConfigDTO(
            expected_revision=0, historyResourcesByDepartment=grants,
        ))
        assert (await admin.get_workspace(2027))["state"]["historyResourcesByDepartment"] == grants
        for service in (owner, lead):
            assert (await service.identity())["historyExpenseResources"] == ["Capex"]
            workspace = await service.get_workspace(2027)
            assert workspace["identity"]["historyExpenseResources"] == ["Capex"]
            assert {row["id"] for row in workspace["data"]["dealers"]} == {"d1", "d2"}
            for row in workspace["data"]["dealers"]:
                history = row["history"]
                assert history["resources2025"] == {"Capex": 400}
                assert history["resources2026Ytd"] == {"Capex": 40}
                assert history["totalInvestment2025"] == 1000
                assert history["totalInvestment2026Ytd"] == 100
                assert history["yield"] == 0.5

        assert (await admin.identity())["historyExpenseResources"] == [
            "MRD", "SP&A", "ICE Rebate", "Capex",
        ]
        manager = WorkspaceService(session, user("management"))
        assert (await manager.identity())["historyExpenseResources"] == [
            "MRD", "SP&A", "ICE Rebate", "Capex",
        ]
        ice = WorkspaceService(session, user("lead", ("ICE",)))
        assert (await ice.identity())["historyExpenseResources"] == []
        capex = WorkspaceService(session, user("owner", ("NRD",)))
        assert (await capex.identity())["historyExpenseResources"] == ["Capex"]

        log = await session.scalar(select(BudgetChangeLogDO))
        assert log.operation_type == "CONFIG_UPDATE"
        assert log.before_data["historyResourcesByDepartment"] == {}
        assert log.after_data["historyResourcesByDepartment"] == grants

        for editor, revision, mapping, status_code in (
            (admin, 0, {}, 409),
            (admin, 1, {"UNREGISTERED": ["Capex"]}, 422),
            (AdminService(session, lead.user), 1, {}, 403),
        ):
            with pytest.raises(HTTPException) as failure:
                await editor.update_config(AdminConfigDTO(
                    expected_revision=revision, historyResourcesByDepartment=mapping,
                ))
            assert failure.value.status_code == status_code
        assert (await admin.get_workspace(2027))["state"]["historyResourcesByDepartment"] == grants
    finally:
        await session.close()
        await session.bind.dispose()


@pytest.mark.asyncio
async def test_department_alias_projects_snapshots_without_mutating_them():
    from app.models.do.workspace import WorkspaceConfigDO

    session = await _session()
    try:
        config = await session.get(WorkspaceConfigDO, 1)
        config.reference = {**config.reference, "departmentAliases": {"OLD": "NRD"}}
        await session.commit()
        service = WorkspaceService(session, user("admin"))
        original = {"department": "OLD", "sector": "PCMO", "rows": []}
        projected = await service._project_legacy_items([original])
        assert projected[0]["department"] == "NRD"
        assert original["department"] == "OLD"
    finally:
        await session.close()
        await session.bind.dispose()


@pytest.mark.parametrize("mapping", [
    {"MKT": ["New Planning Type"]}, {"MKT": ["Capex", "Capex"]},
    {"PCMO|MKT": ["MRD"]}, {"MKT": [], "mkt": []},
])
def test_rejects_invalid_department_history_grants(mapping):
    with pytest.raises(ValidationError):
        AdminConfigDTO(expected_revision=0, historyResourcesByDepartment=mapping)
