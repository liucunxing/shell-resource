"""HTTP contract tests with the real email dependency and SQLite transactions."""

from decimal import Decimal
from hashlib import md5
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.controllers.workbench_controller import manual_auth_router, router
from app.core.exception_handlers import register_exception_handlers
from app.db.session import get_db_session
from app.dependencies import workbench_user
from app.models.do.budget import BudgetDO
from app.models.do.distributor_history import distributor_sellin_resource_history
from app.models.do.workspace import BudgetChangeLogDO, UserPermissionDO, WorkspaceConfigDO
from test_workspace import _session


@pytest_asyncio.fixture
async def api():
    seed = await _session()
    engine = seed.bind
    for index, (email, role, dept, sectors) in enumerate(
        [
            ("b@example.com", "owner", "MKT", ["PCMO"]),
            ("lead@example.com", "lead", "MKT", ["PCMO"]),
            ("management@example.com", "management", None, ["PCMO", "CRTO", "B2B", "OEM"]),
            ("admin@example.com", "admin", None, None),
            ("bad@example.com", "unknown", None, None),
            ("missing@example.com", "owner", None, None),
        ],
        2,
    ):
        seed.add(
            UserPermissionDO(
                id=index,
                email=email,
                role=role,
                display_name=role,
                department=dept,
                sector=sectors,
                enabled=True,
            )
        )
    await seed.commit()
    await seed.close()
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix="/api/v1/workbench")
    app.include_router(manual_auth_router, prefix="/api/v1/workbench")

    async def database():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    app.dependency_overrides[get_db_session] = database
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1/workbench/"
    ) as client:
        yield client, engine
    await engine.dispose()


def headers(email="a@example.com"):
    return {"X-User-Email": email}


@pytest.mark.asyncio
async def test_manual_login_requires_password_but_existing_md5_handoff_remains(api, monkeypatch):
    client, _ = api
    password = "synthetic-test-password"
    settings = workbench_user.get_settings().model_copy(update={
        "app_env": "development",
        "manual_login_password": SecretStr(password),
        "manual_login_signing_key": SecretStr("test-signing-key-" * 3),
    })
    monkeypatch.setattr(workbench_user, "get_settings", lambda: settings)
    email = "admin@example.com"
    digest = md5(email.encode(), usedforsecurity=False).hexdigest()
    handoff = await client.get("identity", headers=headers(digest))
    assert handoff.status_code == 200
    assert (await client.get("identity", headers=headers(email))).status_code == 401
    missing = await client.post("manual-login", json={"email": email})
    assert missing.status_code == 422
    denied = await client.post("manual-login", json={"email": email, "password": "wrong"})
    assert denied.status_code == 401
    assert denied.json()["msg"] == "密码不正确。"
    login = await client.post("manual-login", json={"email": email, "password": password})
    assert login.status_code == 200 and login.headers["cache-control"] == "no-store"
    session_headers = {"Authorization": "Bearer " + login.json()["data"]["sessionToken"]}
    identity = await client.get("identity", headers=session_headers)
    assert identity.json()["data"] == handoff.json()["data"]


@pytest.mark.asyncio
async def test_md5_identity_and_manual_email_resolve_same_permissions(api):
    client, engine = api
    digest = md5(b"a@example.com", usedforsecurity=False).hexdigest()
    direct = await client.get("identity", headers=headers(digest.upper()))
    manual = await client.get("identity", headers=headers(" A@Example.Com "))
    assert direct.status_code == manual.status_code == 200
    assert direct.json()["data"] == manual.json()["data"]
    assert (await client.get("identity", headers=headers("0" * 32))).status_code == 403

    async with AsyncSession(engine) as session:
        permission = await session.scalar(
            select(UserPermissionDO).where(UserPermissionDO.email == "a@example.com")
        )
        permission.enabled = False
        await session.commit()
    assert (await client.get("identity", headers=headers(digest))).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role,sectors,expected",
    [
        ("owner", ["PCMO"], ["d1", "d2"]),
        ("lead", ["CRTO"], ["d3"]),
        ("lead", ["PCMO", "CRTO"], ["d1", "d2", "d3"]),
        ("lead", ["B2B"], []),
        ("owner", [], []),
        ("lead", [], []),
        ("admin", [], ["d1", "d2", "d3"]),
        ("management", ["PCMO", "CRTO"], ["d1", "d2", "d3"]),
    ],
)
async def test_dealer_sector_scope_for_history_and_directory(api, role, sectors, expected):
    client, engine = api
    email = "a@example.com" if role == "owner" else f"{role}@example.com"
    async with AsyncSession(engine) as session:
        permission = await session.scalar(
            select(UserPermissionDO).where(UserPermissionDO.email == email)
        )
        permission.sector = sectors
        await session.execute(
            distributor_sellin_resource_history.insert(),
            [
                {
                    "distributor_code": "d1",
                    "distributor_name": "Dealer 1",
                    "sector": "CRTO",
                    "volume_2025": 999,
                }
            ],
        )
        await session.commit()

    # Request parameters must never override the authenticated user's sector scope.
    response = await client.get("workspace?planning_year=2027&sector=OEM", headers=headers(email))
    assert response.status_code == 200
    dealers = response.json()["data"]["data"]["dealers"]
    expected_keys = {(code, "CRTO" if code == "d3" else "PCMO") for code in expected}
    assert {(dealer["id"], dealer["sector"]) for dealer in dealers} == expected_keys
    response = await client.get("distributors?sector=OEM", headers=headers(email))
    if role in {"owner", "lead"} and not sectors:
        assert response.status_code == 403
    else:
        assert response.status_code == 200
        assert {
            (dealer["id"], dealer["sector"]) for dealer in response.json()["data"]
        } == expected_keys  # unknown status is excluded from both endpoints


@pytest.mark.asyncio
async def test_admin_budget_full_edit_and_delete_http_contract(api):
    client, engine = api
    admin = headers("admin@example.com")
    item = {
        "name": "HTTP CRUD",
        "sector": "PCMO",
        "department": "MKT",
        "resourceType": "capex",
        "ownerId": "a@example.com",
        "budget": 10,
    }
    response = await client.post(
        "admin/budgets",
        headers=admin,
        json={
            "planning_year": 2027,
            "items": [item],
        },
    )
    assert response.status_code == 200
    async with AsyncSession(engine) as session:
        budget = await session.scalar(
            select(BudgetDO).where(BudgetDO.initiative_name == "HTTP CRUD")
        )
        budget_id = budget.id
    url = f"admin/budgets/{budget_id}"
    edit = {
        **item,
        "name": "HTTP edited",
        "sector": "B2B",
        "ownerId": "B@EXAMPLE.COM",
        "expected_revision": 0,
    }
    assert (await client.put(url, headers=headers(), json=edit)).status_code == 403
    assert (
        await client.request("DELETE", url, headers=headers(), json={"expected_revision": 0})
    ).status_code == 403
    response = await client.put(url, headers=admin, json=edit)
    assert response.status_code == 200 and response.json()["data"]["updated_id"] == budget_id
    assert (await client.put(url, headers=admin, json=edit)).status_code == 409
    response = await client.request("DELETE", url, headers=admin, json={"expected_revision": 1})
    assert response.status_code == 200 and response.json()["data"]["deleted_id"] == budget_id
    assert (await client.put(url, headers=admin, json=edit)).status_code == 404


@pytest.mark.asyncio
async def test_http_auth_and_role_boundaries(api):
    client, _ = api
    assert (await client.get("workspace?planning_year=2027")).status_code == 401
    for email in ("bad@example.com", "missing@example.com", "absent@example.com"):
        assert (
            await client.get("workspace?planning_year=2027", headers=headers(email))
        ).status_code == 403
    assert (await client.get("initiatives/2/draft", headers=headers())).status_code == 404
    assert (
        await client.get("initiatives/1/draft", headers=headers("lead@example.com"))
    ).status_code == 200
    for email in ("management@example.com", "admin@example.com"):
        response = await client.get("initiatives/1/draft", headers=headers(email))
        assert response.status_code == (200 if email.startswith("admin") else 403)
        assert (await client.get("my-initiatives", headers=headers(email))).status_code == 403
    for email in ("lead@example.com", "management@example.com", "admin@example.com"):
        response = await client.put(
            "initiatives/1/draft", headers=headers(email), json={"expected_revision": 0}
        )
        assert response.status_code == 403
        response = await client.post(
            "initiatives/1/distributor-allocations",
            headers=headers(email),
            json={"distributor_code": "d1", "distributor_budget_amount": 20},
        )
        assert response.status_code == 403


@pytest.mark.asyncio
async def test_owner_loads_sector_scoped_history_and_distributor_directory(api):
    client, _ = api
    response = await client.get("workspace?planning_year=2027", headers=headers())
    assert response.status_code == 200
    dealers = response.json()["data"]["data"]["dealers"]
    assert [dealer["id"] for dealer in dealers] == ["d1", "d2"]

    response = await client.get("distributors", headers=headers())
    assert response.status_code == 200
    assert response.json()["data"] == [
        {
            "id": "d1",
            "code": "d1",
            "name": "Dealer 1",
            "sector": "PCMO",
            "sd": None,
            "rsm": None,
            "status": "active",
        },
        {
            "id": "d2",
            "code": "d2",
            "name": "Dealer 2",
            "sector": "PCMO",
            "sd": None,
            "rsm": None,
            "status": "active",
        },
    ]
    assert (
        await client.get("distributors", headers=headers("lead@example.com"))
    ).status_code == 200


@pytest.mark.asyncio
async def test_actual_auth_transaction_legacy_crud_and_other_totals(api):
    client, engine = api
    draft = {
        "expected_revision": 0,
        "otherBudgets": [{"id": "OB-temp", "reasonId": "misc", "amount": "10.00", "note": "test"}],
    }
    response = await client.put("initiatives/1/draft", headers=headers(), json=draft)
    assert response.status_code == 200, response.text
    response = await client.post(
        "initiatives/1/distributor-allocations",
        headers=headers(),
        json={"distributor_code": "d1", "distributor_budget_amount": 40},
    )
    assert response.status_code == 200, response.text
    allocation = response.json()["data"]["id"]
    duplicate = await client.post(
        "initiatives/1/distributor-allocations",
        headers=headers(),
        json={"distributor_code": "d1", "distributor_budget_amount": 20},
    )
    assert duplicate.status_code == 409
    null_amount = await client.patch(
        f"initiatives/1/distributor-allocations/{allocation}",
        headers=headers(),
        json={"distributor_budget_amount": None},
    )
    assert null_amount.status_code == 422
    response = await client.patch(
        f"initiatives/1/distributor-allocations/{allocation}",
        headers=headers(),
        json={"distributor_budget_amount": 50},
    )
    assert response.status_code == 200, response.text
    summary = (await client.get("initiatives/1/budget-summary", headers=headers())).json()["data"]
    assert Decimal(str(summary["allocated_amount"])) == 60
    assert Decimal(str(summary["unexplained_difference"])) == 40
    assert (
        await client.delete(
            f"initiatives/1/distributor-allocations/{allocation}", headers=headers()
        )
    ).status_code == 200
    async with AsyncSession(engine) as session:
        budget = await session.get(BudgetDO, 1)
        assert budget.revision == 4 and budget.status == 0
        assert budget.allocate_budget_amount == 10
        assert len((await session.scalars(select(BudgetChangeLogDO))).all()) == 4


@pytest.mark.asyncio
async def test_publications_stay_immutable_and_frontend_shape(api):
    client, _ = api
    payload = {"expected_revision": 0, "rows": [{"dealerId": "d1", "amount": 90}]}
    assert (
        await client.put("initiatives/1/draft", headers=headers(), json=payload)
    ).status_code == 200
    assert (
        await client.post("initiatives/1/publish", headers=headers(), json={"expected_revision": 1})
    ).status_code == 422
    payload.update(
        expected_revision=1,
        otherBudgets=[{"id": "OB-new", "reasonId": "misc", "amount": 10, "note": "reason"}],
    )
    assert (
        await client.put("initiatives/1/draft", headers=headers(), json=payload)
    ).status_code == 200
    response = await client.post(
        "initiatives/1/publish", headers=headers(), json={"expected_revision": 2}
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["guideVersion"] == 3
    assert "reference" in response.json()["data"]
    state = (await client.get("workspace?planning_year=2027", headers=headers())).json()["data"][
        "state"
    ]
    assert set(state["departments"]) == {"MKT", "ICE", "NRD"}
    assert state["initiatives"][0]["publishedRevision"] == 2
    assert (
        await client.put("initiatives/1/draft", headers=headers(), json={"expected_revision": 2})
    ).status_code == 200
    manager = (
        await client.get("workspace?planning_year=2027", headers=headers("management@example.com"))
    ).json()["data"]["state"]
    assert manager["initiatives"][0]["rows"][0]["amount"] == 90
    assert manager["initiatives"][0]["status"] == "completed"
    for email in ("a@example.com", "lead@example.com", "management@example.com"):
        assert (
            await client.get("initiatives/1/publications", headers=headers(email))
        ).status_code == 200
    assert (
        await client.get("initiatives/1/publications", headers=headers("admin@example.com"))
    ).status_code == 200
    payload.update(expected_revision=3)
    await client.put("initiatives/1/draft", headers=headers(), json=payload)
    await client.post("initiatives/1/publish", headers=headers(), json={"expected_revision": 4})
    history = (await client.get("initiatives/1/publications", headers=headers())).json()["data"]
    assert [item["number"] for item in history] == [1, 2]
    assert history[-1]["publishedRevision"] == 4


@pytest.mark.asyncio
async def test_validation_is_atomic_disabled_reason_retention(api):
    client, engine = api
    for payload in (
        {"rows": [{"dealerId": "unknown", "amount": 1}]},
        {"otherBudgets": [{"reasonId": "unknown", "amount": 1}]},
        {"rows": [{"dealerId": "d1", "amount": 1}, {"dealerId": "d1", "amount": 2}]},
    ):
        response = await client.put(
            "initiatives/1/draft", headers=headers(), json={"expected_revision": 0, **payload}
        )
        assert response.status_code == 422
    payload = {
        "expected_revision": 0,
        "otherBudgets": [{"reasonId": "misc", "amount": 4, "note": "old"}],
    }
    response = await client.put("initiatives/1/draft", headers=headers(), json=payload)
    row = response.json()["data"]["otherBudgets"][0]
    async with AsyncSession(engine) as session:
        config = await session.get(WorkspaceConfigDO, 1)
        config.budget_reasons = [{"id": "misc", "enabled": False}]
        await session.commit()
    assert (
        await client.put(
            "initiatives/1/draft",
            headers=headers(),
            json={"expected_revision": 1, "otherBudgets": [row]},
        )
    ).status_code == 200
    row["amount"] = 5
    assert (
        await client.put(
            "initiatives/1/draft",
            headers=headers(),
            json={"expected_revision": 2, "otherBudgets": [row]},
        )
    ).status_code == 422
    assert (
        await client.put("initiatives/1/draft", headers=headers(), json={"expected_revision": 0})
    ).status_code == 409
    current = (await client.get("initiatives/1/draft", headers=headers())).json()["data"]
    assert current["revision"] == 2 and current["otherBudgets"][0]["amount"] == 4


@pytest.mark.asyncio
async def test_scope_year_and_unfiltered_summary(api):
    client, engine = api
    async with AsyncSession(engine) as session:
        first = await session.get(BudgetDO, 1)
        first.planning_year = 2028
        await session.commit()
    assert (await client.get("initiatives/1/draft", headers=headers())).status_code == 200
    assert (await client.get("initiatives/1/budget-summary", headers=headers())).status_code == 200
    async with AsyncSession(engine) as session:
        first = await session.get(BudgetDO, 1)
        first.planning_year = 2027
        first.sector = "another"
        await session.commit()
    assert (await client.get("initiatives/1/draft", headers=headers())).status_code == 200
    state = (await client.get("workspace?planning_year=2027", headers=headers())).json()["data"][
        "state"
    ]
    assert [item["id"] for item in state["initiatives"]] == ["1"]
    assert state["initiatives"][0]["sector"] == "another"
    lead_state = (
        await client.get("workspace?planning_year=2027", headers=headers("lead@example.com"))
    ).json()["data"]["state"]
    assert {item["id"] for item in lead_state["initiatives"]} == {"1", "2"}
    result = (
        await client.get(
            "my-initiatives?initiative_keyword=absent", headers=headers("b@example.com")
        )
    ).json()["data"]
    assert result["initiatives"] == []
    assert result["responsible_budget"]["initiative_count"] == 1


@pytest.mark.asyncio
async def test_append_import_duplicate_batch_rolls_back(api):
    client, engine = api
    await client.post(
        "initiatives/1/distributor-allocations",
        headers=headers(),
        json={"distributor_code": "d1", "distributor_budget_amount": 10},
    )
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row><c r="A1" t="inlineStr"><is><t>distributor_code</t></is></c>'
            '<c r="B1" t="inlineStr"><is><t>distributor_budget_amount</t></is></c>'
            '<c r="C1" t="inlineStr"><is><t>description</t></is></c></row>'
            '<row><c r="A2" t="inlineStr"><is><t>d2</t></is></c><c r="B2"><v>20</v></c></row>'
            '<row><c r="A3" t="inlineStr"><is><t>d1</t></is></c><c r="B3"><v>30</v></c></row>'
            "</sheetData></worksheet>",
        )
    response = await client.post(
        "initiatives/1/distributor-allocations/import",
        headers=headers(),
        files={"file": ("batch.xlsx", output.getvalue())},
    )
    assert response.status_code == 409, response.text
    rows = (await client.get("initiatives/1/distributor-allocations", headers=headers())).json()[
        "data"
    ]
    assert len(rows) == 1 and rows[0]["distributor_code"] == "d1"


@pytest.mark.asyncio
async def test_lead_can_own_allocate_publish_but_not_edit_other_projects(api):
    client, engine = api
    lead = headers("lead@example.com")
    # Assign the Lead a project in their second authorized department.
    async with AsyncSession(engine, expire_on_commit=False) as session:
        user = await session.scalar(
            select(UserPermissionDO).where(UserPermissionDO.email == "lead@example.com")
        )
        user.department = ["MKT", "ICE"]
        budget = await session.get(BudgetDO, 1)
        budget.department = "ICE"
        await session.commit()
    response = await client.put(
        "admin/budgets",
        headers=headers("admin@example.com"),
        json={
            "items": [
                {"id": 1, "expected_revision": 0, "budget": 100, "ownerId": "lead@example.com"}
            ]
        },
    )
    assert response.status_code == 200, response.text
    response = await client.put(
        "initiatives/1/draft",
        headers=lead,
        json={"expected_revision": 1, "rows": [{"dealerId": "d1", "amount": 100}]},
    )
    assert response.status_code == 200, response.text
    response = await client.post(
        "initiatives/1/publish", headers=lead, json={"expected_revision": 2}
    )
    assert response.status_code == 200, response.text
    response = await client.post(
        "initiatives/1/distributor-allocations",
        headers=lead,
        json={"distributor_code": "d2", "distributor_budget_amount": 0},
    )
    assert response.status_code == 200, response.text
    allocation_id = response.json()["data"]["id"]
    assert (
        await client.patch(
            f"initiatives/1/distributor-allocations/{allocation_id}",
            headers=lead,
            json={"distributor_budget_amount": 1},
        )
    ).status_code == 200
    assert (
        await client.delete(f"initiatives/1/distributor-allocations/{allocation_id}", headers=lead)
    ).status_code == 200
    assert (
        await client.put("initiatives/2/draft", headers=lead, json={"expected_revision": 0})
    ).status_code == 403
    assert (
        await client.post("initiatives/2/publish", headers=lead, json={"expected_revision": 0})
    ).status_code == 403
    assert (
        await client.put("initiatives/1/draft", headers=headers(), json={"expected_revision": 5})
    ).status_code == 404
    async with AsyncSession(engine) as session:
        budget = await session.get(BudgetDO, 1)
        user = await session.scalar(
            select(UserPermissionDO).where(UserPermissionDO.email == "lead@example.com")
        )
        user.department = ["MKT"]
        await session.commit()
    assert (
        await client.put("initiatives/1/draft", headers=lead, json={"expected_revision": 5})
    ).status_code == 404


@pytest.mark.asyncio
async def test_multiple_departments_scope_writes_publications_and_revocation(api):
    client, engine = api
    async with AsyncSession(engine, expire_on_commit=False) as session:
        for email in ("a@example.com", "lead@example.com"):
            user = await session.scalar(
                select(UserPermissionDO).where(UserPermissionDO.email == email)
            )
            user.department = ["MKT", "ICE"]
        for number, dep, owner in [(3, "ICE", "a"), (4, "CAPEX", "a"), (5, "ICE", "b")]:
            session.add(
                BudgetDO(
                    id=number,
                    planning_year=2027,
                    sector="PCMO",
                    department=dep,
                    resource_type="MRD",
                    initiative_name=f"Multi {number}",
                    plan_budget_amount=100,
                    allocate_budget_amount=0,
                    owner_email=f"{owner}@example.com",
                    revision=0,
                    status=0,
                    input_source="TEST",
                )
            )
        await session.commit()
    for email, ids in [("a@example.com", {"1", "3"}), ("lead@example.com", {"1", "2", "3", "5"})]:
        response = await client.get("workspace?planning_year=2027", headers=headers(email))
        assert response.status_code == 200, response.text
        body = response.json()["data"]
        assert body["identity"]["department"] == ["MKT", "ICE"]
        assert {i["id"] for i in body["state"]["initiatives"]} == ids
        legacy = await client.get("my-initiatives", headers=headers(email))
        assert legacy.status_code == 200, legacy.text
        assert {str(i["id"]) for i in legacy.json()["data"]["initiatives"]} == ids
        assert (await client.get("initiatives/4/draft", headers=headers(email))).status_code == 404
    assert (await client.get("initiatives/5/draft", headers=headers())).status_code == 404
    draft = {"expected_revision": 0, "rows": [{"dealerId": "d1", "amount": 100, "note": "test"}]}
    assert (
        await client.put("initiatives/3/draft", headers=headers("lead@example.com"), json=draft)
    ).status_code == 403
    saved = await client.put("initiatives/3/draft", headers=headers(), json=draft)
    assert saved.status_code == 200, saved.text
    published = await client.post(
        "initiatives/3/publish", headers=headers(), json={"expected_revision": 1}
    )
    assert published.status_code == 200, published.text
    assert (
        await client.get("initiatives/3/publications", headers=headers("lead@example.com"))
    ).status_code == 200
    async with AsyncSession(engine, expire_on_commit=False) as session:
        user = await session.get(UserPermissionDO, 1)
        user.department = ["MKT"]
        await session.commit()
    assert (await client.get("initiatives/3/draft", headers=headers())).status_code == 404
    assert (
        await client.put("initiatives/3/draft", headers=headers(), json=draft)
    ).status_code == 404
    async with AsyncSession(engine, expire_on_commit=False) as session:
        user = await session.get(UserPermissionDO, 1)
        user.department = []
        await session.commit()
    assert (await client.get("workspace?planning_year=2027", headers=headers())).status_code == 403
