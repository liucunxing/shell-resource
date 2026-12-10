from dataclasses import replace
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.models.do.budget import BudgetDO
from app.models.do.planning import PlanningVersionDO
from app.models.do.workspace import UserPermissionDO
from app.schemas.dto.planning import VersionInitiativesImportDTO
from app.schemas.dto.workbench import (
    AdminConfigDTO,
    AdminUserProjectRemovalDTO,
    AdminUsersImportDTO,
    AdminUserUpdateDTO,
)
from app.services.admin_service import AdminService
from test_planning_workflow import act, prepare, submit, user
from test_workspace import _session, _workspace_service


async def users_setup():
    session = await _session()
    session.add_all([
        UserPermissionDO(email="admin@example.com", display_name="Admin", role="admin",
                         department=[], sector=[], enabled=True,
                         affiliation_sector="PCMO", affiliation_department="MKT"),
        UserPermissionDO(email="lead@example.com", display_name="Lead", role="lead",
                         department=["MKT"], sector=["PCMO"], enabled=True,
                         affiliation_sector="PCMO", affiliation_department="MKT"),
    ])
    await session.commit()
    return session, AdminService(session, user("admin@example.com", "admin"))


def person(email="new@example.com", role="owner", **patch):
    return {
        "email": email, "display_name": "New", "role": role,
        "department": ["MKT"], "sector": ["PCMO"], "enabled": True,
        "affiliation_sector": "PCMO", "affiliation_department": "MKT", **patch,
    }


@pytest.mark.asyncio
async def test_users_import_preview_commit_and_stale_revision():
    session, service = await users_setup()
    revision = await service.users_revision()
    data = dict(expected_revision=revision, items=[person()])
    assert (await service.import_users(AdminUsersImportDTO(**data)))["created"] == 1
    assert await service.users_revision() == revision
    result = await service.import_users(AdminUsersImportDTO(**data, preview=False))
    assert result["created"] == 1 and result["revision"] != revision
    with pytest.raises(HTTPException) as error:
        await service.import_users(AdminUsersImportDTO(**data, preview=False))
    assert error.value.status_code == 409
    await session.close()


@pytest.mark.asyncio
async def test_users_import_invalid_final_scope_last_admin_and_preview_identity():
    session, service = await users_setup()
    revision = await service.users_revision()
    for rows in [
        [person(), person("bad@example.com", sector=["B2B"])],
        [person("admin@example.com", "admin", enabled=False, department=[], sector=[])],
        [person("a@example.com", display_name="Changed existing owner")],
    ]:
        with pytest.raises(HTTPException):
            await service.import_users(AdminUsersImportDTO(
                expected_revision=revision, items=rows, preview=False,
            ))
        assert await service.users_revision() == revision
    preview_service = AdminService(
        session, replace(service.user, preview_actor_email="other@x.com"),
    )
    with pytest.raises(HTTPException) as error:
        await preview_service.import_users(AdminUsersImportDTO(
            expected_revision=revision, items=[person()],
        ))
    assert error.value.status_code == 403
    await session.close()


@pytest.mark.asyncio
async def test_users_batch_lead_and_owner_validate_final_state_not_row_order():
    session, service = await users_setup()
    result = await service.import_users(AdminUsersImportDTO(
        expected_revision=await service.users_revision(), preview=False,
        items=[person("b2b@example.com", sector=["B2B"]),
               person("b2b-lead@example.com", "lead", sector=["B2B"])],
    ))
    assert result["created"] == 2
    await session.close()


@pytest.mark.asyncio
async def test_users_import_tolerates_unrelated_legacy_gaps_but_rejects_new_gaps():
    session, service = await users_setup()
    session.add(UserPermissionDO(
        email="legacy@example.com", display_name="Legacy", role="owner",
        department=["ICE"], sector=["B2B"], enabled=True,
        affiliation_sector="B2B", affiliation_department="ICE",
    ))
    await session.commit()
    revision = await service.users_revision()
    unrelated = dict(
        expected_revision=revision,
        items=[person("manager@example.com", "management", department=[], sector=["PCMO"])],
    )
    assert (await service.import_users(AdminUsersImportDTO(**unrelated)))["created"] == 1
    assert await service.users_revision() == revision
    saved = await service.import_users(AdminUsersImportDTO(**unrelated, preview=False))
    revision = saved["revision"]
    for changes in [
        [person("lead@example.com", "lead", enabled=False)],
        [person("uncovered@example.com", department=["ICE"], sector=["B2B"])],
        [person("legacy@example.com", sector=["PCMO"], department=["ICE"])],
    ]:
        with pytest.raises(HTTPException) as error:
            await service.import_users(AdminUsersImportDTO(
                expected_revision=revision, items=changes, preview=False,
            ))
        assert error.value.status_code == 422
        assert await service.users_revision() == revision
    await session.close()


@pytest.mark.asyncio
async def test_version_import_atomic_preview_and_revision():
    session, service, budgets = await prepare()
    budget_id = budgets[0].id
    item = dict(id=budget_id, name="Imported", sector="PCMO", department="MKT",
                resourceType="MRD", ownerId="a@example.com", budget=100,
                enabled=True, reason="修正归属")
    before_name = budgets[0].initiative_name
    payload = dict(expected_revision=1, items=[item])
    result = await service.import_initiatives("202701", VersionInitiativesImportDTO(**payload))
    assert result["version"]["revision"] == 1
    assert (await session.get(BudgetDO, budget_id)).initiative_name == before_name
    with pytest.raises(HTTPException):
        await service.import_initiatives("202701", VersionInitiativesImportDTO(
            expected_revision=1, preview=False,
            items=[item, {**item, "id": None, "name": "Bad", "ownerId": "missing@example.com"}],
        ))
    assert (await session.get(BudgetDO, budget_id)).initiative_name == before_name
    assert (await session.get(PlanningVersionDO, "202701")).revision == 1
    result = await service.import_initiatives(
        "202701", VersionInitiativesImportDTO(**payload, preview=False),
    )
    assert result["version"]["revision"] == 2
    assert (await session.get(BudgetDO, budget_id)).initiative_name == "Imported"
    assert result["version"]["published"] is True
    assert result["version"]["open"] is True
    await session.close()


@pytest.mark.asyncio
async def test_legend_colors_roundtrip_and_workspace_projection():
    session, service = await users_setup()
    result = await service.update_config(AdminConfigDTO(
        expected_revision=0,
        legendColors={"resources": {"MRD": "#abcdef"}, "initiatives": {"key": "#001122"}},
    ))
    assert result["legendColors"]["resources"]["MRD"] == "#ABCDEF"
    workspace = await _workspace_service(session, user()).get_workspace(2027)
    assert workspace["state"]["legendColors"] == result["legendColors"]
    cleared = await service.update_config(AdminConfigDTO(expected_revision=1, legendColors={}))
    assert cleared["legendColors"] == {}
    await session.close()


def test_import_and_color_validation():
    for value in [{"resources": {"MRD": "red"}}, {"unknown": {}}, {"resources": {"": "#123456"}}]:
        with pytest.raises(ValidationError):
            AdminConfigDTO(expected_revision=0, legendColors=value)
    with pytest.raises(ValidationError):
        AdminUsersImportDTO(expected_revision="a" * 64, items=[person(), person()])


@pytest.mark.asyncio
async def test_import_skips_unchanged_items_and_accepts_empty_reason():
    session, service, budgets = await prepare()
    budget = budgets[0]
    item = dict(id=budget.id, name=budget.initiative_name, sector=budget.sector,
                department=budget.department, resourceType=budget.resource_type,
                ownerId=budget.owner_email, budget=budget.plan_budget_amount,
                enabled=budget.enabled)
    version = await session.get(PlanningVersionDO, "202701")
    revision, budget_revision = version.revision, budget.revision
    result = await service.import_initiatives("202701", VersionInitiativesImportDTO(
        expected_revision=revision, items=[item], preview=False,
    ))
    assert result["version"]["revision"] == revision
    assert (await session.get(BudgetDO, budget.id)).revision == budget_revision
    result = await service.import_initiatives("202701", VersionInitiativesImportDTO(
        expected_revision=revision, items=[{**item, "budget": item["budget"] + 1}], preview=False,
    ))
    assert result["version"]["revision"] == revision + 1
    assert (await session.get(BudgetDO, budget.id)).revision == budget_revision + 1
    await session.close()


@pytest.mark.asyncio
async def test_import_removal_preview_commit_and_stale_revision():
    session, service, budgets = await prepare()
    removed_id, kept_id = budgets[0].id, budgets[1].id
    original_revision = (await session.get(PlanningVersionDO, "202701")).revision
    payload = dict(expected_revision=original_revision, deleted_ids=[removed_id])
    preview = await service.import_initiatives("202701", VersionInitiativesImportDTO(**payload))
    assert preview["deleted"] == 1
    assert (await session.get(BudgetDO, removed_id)).deleted_at is None
    await service.import_initiatives(
        "202701", VersionInitiativesImportDTO(**payload, preview=False),
    )
    removed = await session.get(BudgetDO, removed_id)
    assert removed.deleted_at is not None and not removed.enabled
    assert (await session.get(BudgetDO, kept_id)).deleted_at is None
    assert await service.repository.get_scoped_budget(removed_id, None, None, None, None) is None
    with pytest.raises(HTTPException) as error:
        await service.import_initiatives(
            "202701", VersionInitiativesImportDTO(**payload, preview=False),
        )
    assert error.value.status_code == 409
    await session.close()


@pytest.mark.asyncio
async def test_import_removal_preserves_submissions_and_rolls_back_as_a_batch():
    session, service, budgets = await prepare()
    ids = [budget.id for budget in budgets]
    for budget in budgets:
        await submit(session, budget)
    await act(session, "confirm")
    version = await session.get(PlanningVersionDO, "202701")
    revision = version.revision
    before = await service.state(ids[0])
    publication_id = before.publication_id
    invalid = dict(name="Invalid", sector="PCMO", department="MKT", resourceType="MRD",
                   ownerId="missing@example.com", budget=10, enabled=True)
    with pytest.raises(HTTPException):
        await service.import_initiatives("202701", VersionInitiativesImportDTO(
            expected_revision=revision, deleted_ids=[ids[0]], items=[invalid], preview=False,
        ))
    assert (await session.get(BudgetDO, ids[0])).deleted_at is None
    assert (await service.state(ids[0])).confirmed_publication_id == publication_id
    await service.import_initiatives("202701", VersionInitiativesImportDTO(
        expected_revision=revision, deleted_ids=[ids[0]], preview=False,
    ))
    assert (await service.state(ids[0])).publication_id == publication_id
    assert (await service.state(ids[1])).confirmed_publication_id is None
    assert await service.repository.publications_for(ids[0])
    await session.close()


@pytest.mark.asyncio
async def test_bulk_user_project_removal_preserves_submissions_and_unlocks_scope():
    session, planning, budgets = await prepare()
    try:
        for budget in budgets:
            await submit(session, budget)
        await act(session, "confirm")
        version = await session.get(PlanningVersionDO, "202701")
        revision = version.revision
        removed_id, kept_id = budgets[0].id, budgets[1].id
        publication_id = (await planning.state(removed_id)).publication_id
        await planning.remove_projects({version.id: version}, [budgets[0]], "测试移除")
        await session.commit()
        removed = await session.get(BudgetDO, removed_id)
        removed_state = await planning.state(removed_id)
        kept_state = await planning.state(kept_id)
        assert removed.deleted_at is not None and not removed.enabled
        assert removed_state.publication_id == publication_id
        assert removed_state.requires_resubmission
        assert removed_state.confirmed_publication_id is None
        assert kept_state.confirmed_publication_id is None
        assert await planning.repository.publications_for(removed_id)
        assert version.revision == revision + 1
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_user_project_removal_previews_and_preserves_other_owners():
    session, planning, budgets = await prepare()
    budget = budgets[0]
    user_record = await session.scalar(
        select(UserPermissionDO).where(UserPermissionDO.email == budget.owner_email)
    )
    other = PlanningVersionDO(id="202702", name="第二版", planning_year=2027,
                              published=True, open=False, revision=0,
                              created_by="admin@example.com")
    session.add(other)
    copy = BudgetDO(planning_version_id="202702", initiative_key=budget.initiative_key,
                    planning_year=2027, sector=budget.sector, department=budget.department,
                    resource_type=budget.resource_type, initiative_name=budget.initiative_name,
                    owner_email=budget.owner_email, plan_budget_amount=budget.plan_budget_amount,
                    allocate_budget_amount=0, enabled=False, revision=0, status=0,
                    input_source="TEST")
    session.add(copy)
    third = PlanningVersionDO(id="202703", name="第三版", planning_year=2027,
                              published=True, open=False, revision=0,
                              created_by="admin@example.com")
    changed_owner = BudgetDO(planning_version_id="202703", initiative_key=budget.initiative_key,
                             planning_year=2027, sector=budget.sector, department=budget.department,
                             resource_type=budget.resource_type,
                             initiative_name=budget.initiative_name,
                             owner_email="someone-else@example.com", plan_budget_amount=100,
                             allocate_budget_amount=0, enabled=True, revision=0, status=0,
                             input_source="TEST")
    distinct = BudgetDO(planning_version_id="202703", initiative_key="different-project",
                        planning_year=2027, sector=budget.sector, department=budget.department,
                        resource_type=budget.resource_type, initiative_name="另一个项目",
                        owner_email=budget.owner_email, plan_budget_amount=100,
                        allocate_budget_amount=0, enabled=True, revision=0, status=0,
                        input_source="TEST")
    unrelated = BudgetDO(planning_version_id="202703", initiative_key="other-department",
                         planning_year=2027, sector=budget.sector, department="ICE",
                         resource_type=budget.resource_type, initiative_name="其他部门",
                         owner_email=budget.owner_email, plan_budget_amount=100,
                         allocate_budget_amount=0, enabled=True, revision=0, status=0,
                         input_source="TEST")
    session.add_all([third, changed_owner, distinct, unrelated])
    await session.commit()
    owner_id, source_id, copy_id, other_id = user_record.id, budget.id, copy.id, changed_owner.id
    distinct_id, unrelated_id = distinct.id, unrelated.id
    revision = (await session.get(PlanningVersionDO, "202701")).revision
    admin = AdminService(session, planning.user)
    data = dict(version_id="202701", expected_revision=revision, project_ids=[source_id],
                departments=[budget.department], scope="department_all")
    with pytest.raises(HTTPException) as denied:
        await AdminService(session, user("owner@example.com")).remove_user_projects(
            owner_id, AdminUserProjectRemovalDTO(**data),
        )
    assert denied.value.status_code == 403
    current = await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(
        **{**data, "scope": "current"},
    ))
    assert [item["id"] for item in current["items"]] == [source_id]
    preview = await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(**data))
    assert {item["id"] for item in preview["items"]} == {source_id, copy_id, distinct_id}
    legacy = await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(
        **{**data, "scope": "all"},
    ))
    assert {item["id"] for item in legacy["items"]} == {source_id, copy_id}
    empty_current = await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(
        **{**data, "version_id": "202703", "expected_revision": 0, "project_ids": []},
    ))
    assert {item["id"] for item in empty_current["items"]} == {source_id, copy_id, distinct_id}
    assert (await session.get(BudgetDO, source_id)).deleted_at is None
    second_version = await session.get(PlanningVersionDO, "202702")
    second_version.revision += 1
    await session.commit()
    with pytest.raises(HTTPException) as error:
        await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(
            **data, preview=False, snapshot=preview["snapshot"],
        ))
    assert error.value.status_code == 409
    preview = await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(**data))
    await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(
        **data, preview=False, snapshot=preview["snapshot"],
    ))
    assert (await session.get(BudgetDO, source_id)).deleted_at is not None
    assert (await session.get(BudgetDO, copy_id)).deleted_at is not None
    assert (await session.get(BudgetDO, distinct_id)).deleted_at is not None
    assert (await session.get(BudgetDO, other_id)).deleted_at is None
    assert (await session.get(BudgetDO, unrelated_id)).deleted_at is None
    await session.close()


@pytest.mark.asyncio
async def test_authorization_removal_selects_only_projects_losing_access():
    session, planning, budgets = await prepare()
    try:
        original = budgets[0]
        owner = await session.scalar(select(UserPermissionDO).where(
            UserPermissionDO.email == original.owner_email,
        ))
        owner.department = ["MKT", "ICE"]
        owner.sector = ["PCMO", "B2B"]
        session.add(PlanningVersionDO(
            id="202702", name="旧版", planning_year=2027, created_by="admin@example.com",
        ))
        projects = []
        for dep, sector, email in [("MKT", "B2B", owner.email),
                                   ("ICE", "PCMO", owner.email),
                                   ("MKT", "B2B", "other@example.com")]:
            project = BudgetDO(planning_version_id="202702",
                               initiative_key=f"{dep}-{sector}-{email}",
                               planning_year=2027, sector=sector, department=dep,
                               resource_type=original.resource_type, initiative_name="测试项目",
                               owner_email=email, plan_budget_amount=1, allocate_budget_amount=0,
                               enabled=True, revision=0, status=0, input_source="TEST")
            session.add(project)
            projects.append(project)
        await session.commit()
        owner_id = owner.id
        original_id = original.id
        sector_id, department_id, other_id = [p.id for p in projects]
        revision = (await session.get(PlanningVersionDO, "202701")).revision
        base = dict(version_id="202701", expected_revision=revision, departments=[],
                    project_ids=[], scope="authorization", proposed_enabled=True,
                    proposed_departments=["MKT", "ICE"], proposed_sectors=["PCMO"])
        admin = AdminService(session, planning.user)
        preview = await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(**base))
        assert {x["id"] for x in preview["items"]} == {sector_id}
        both = await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(
            **{**base, "proposed_departments": ["MKT"]},
        ))
        assert {x["id"] for x in both["items"]} == {sector_id, department_id}
        disabled = await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(
            **{**base, "proposed_enabled": False},
        ))
        assert {x["id"] for x in disabled["items"]} == {original_id, sector_id, department_id}
        with pytest.raises(HTTPException):
            await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(
                **{**base, "proposed_departments": ["MKT"]}, preview=False,
                snapshot=preview["snapshot"],
            ))
        await admin.remove_user_projects(owner_id, AdminUserProjectRemovalDTO(
            **base, preview=False, snapshot=preview["snapshot"],
        ))
        assert (await session.get(BudgetDO, sector_id)).deleted_at is not None
        for project_id in (original_id, department_id, other_id):
            assert (await session.get(BudgetDO, project_id)).deleted_at is None
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_department_change_ignores_superseded_legacy_and_removed_versions():
    session, planning, budgets = await prepare()
    try:
        owner = await session.scalar(
            select(UserPermissionDO).where(UserPermissionDO.email == "a@example.com")
        )
        owner.department = ["MKT", "ICE"]
        session.add_all([
            UserPermissionDO(email="lead-mkt@example.test", display_name="MKT lead", role="lead",
                             department=["MKT"], sector=["PCMO"], enabled=True),
            UserPermissionDO(email="lead-ice@example.test", display_name="ICE lead", role="lead",
                             department=["ICE"], sector=["PCMO"], enabled=True),
            PlanningVersionDO(id="removed", name="Removed", planning_year=2027,
                              published=True, open=False, revision=0,
                              created_by="admin@example.com", deleted_at=datetime.now(UTC)),
            BudgetDO(planning_version_id="removed", initiative_key="old-only", planning_year=2027,
                     sector="PCMO", department="MKT", resource_type="MRD",
                     initiative_name="Removed version project", owner_email=owner.email,
                     plan_budget_amount=100, allocate_budget_amount=0, enabled=True,
                     revision=0, status=0, input_source="TEST"),
        ])
        await session.commit()
        active_owner_project = next(item for item in budgets if item.owner_email == owner.email)
        other_project = next(item for item in budgets if item.owner_email != owner.email)
        owner_id, active_id, other_id = owner.id, active_owner_project.id, other_project.id
        admin = AdminService(session, planning.user)
        payload = AdminUserUpdateDTO(
            email=owner.email, display_name=owner.display_name, role="owner",
            department=["ICE"], sector=["PCMO"], enabled=True,
        )
        with pytest.raises(HTTPException) as blocked:
            await admin.update_user(owner_id, payload)
        assert blocked.value.status_code == 409
        (await session.get(BudgetDO, active_id)).deleted_at = datetime.now(UTC)
        await session.commit()
        result = await admin.update_user(owner_id, payload)
        assert result["department"] == ["ICE"]
        assert (await session.get(BudgetDO, 1)).deleted_at is None  # original legacy row
        assert (await session.get(BudgetDO, other_id)).deleted_at is None
    finally:
        await session.close()
