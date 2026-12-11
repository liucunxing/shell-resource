from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.dealer_identity import dealer_identity
from app.core.distributor_status import distributor_status
from app.core.responses import ApiResponse, success
from app.db.session import get_db_session
from app.dependencies.storage import get_workbench_blob_storage
from app.dependencies.workbench_preview import get_effective_workbench_user
from app.dependencies.workbench_user import WorkbenchUser, authenticate_manual_login
from app.repositories.budget_repository import BudgetDistributorRepository, BudgetRepository
from app.repositories.reference_repository import ReferenceRepository
from app.schemas.dto.workbench import (
    AdminBudgetDeleteDTO,
    AdminBudgetEditDTO,
    AdminBudgetsCreateDTO,
    AdminBudgetsImportDTO,
    AdminBudgetsUpdateDTO,
    AdminConfigDTO,
    AdminUserDTO,
    AdminUserProjectRemovalDTO,
    AdminUsersImportDTO,
    AdminUserUpdateDTO,
    DistributorAllocationCreateDTO,
    DistributorAllocationUpdateDTO,
    InitiativeDraftUpdateDTO,
    ManualLoginDTO,
    PublishDTO,
)
from app.schemas.vo.workbench import (
    DistributorAllocationVO,
    DistributorImportVO,
    InitiativeBudgetSummaryVO,
    MyWorkbenchVO,
)
from app.services.admin_service import AdminService
from app.services.distributor_directory_service import DistributorDirectoryService
from app.services.workbench_service import WorkbenchService
from app.services.workspace_service import WorkspaceService
from app.storage.azure_blob import AzureBlobStorage

router = APIRouter()
manual_auth_router = APIRouter()


@manual_auth_router.post("/manual-login", response_model=ApiResponse[dict[str, str]])
async def manual_login(
    payload: ManualLoginDTO,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ApiResponse[dict[str, str]]:
    token = await authenticate_manual_login(
        session, payload.email, payload.password.get_secret_value(),
    )
    response.headers["Cache-Control"] = "no-store"
    return success({"sessionToken": token})


def _workbench_service(session: AsyncSession, user: WorkbenchUser) -> WorkbenchService:
    return WorkbenchService(
        budget_repository=BudgetRepository(session),
        distributor_repository=BudgetDistributorRepository(session),
        user=user,
    )


def _workspace_service(session: AsyncSession, user: WorkbenchUser) -> WorkspaceService:
    return WorkspaceService(session, user)


def _admin_service(session: AsyncSession, user: WorkbenchUser) -> AdminService:
    return AdminService(session, user)


@router.get("/identity", response_model=ApiResponse[dict], summary="获取当前有效身份与授权范围")
async def get_identity(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
    response: Response,
) -> ApiResponse[dict]:
    response.headers["Cache-Control"] = "no-store"
    return success(await _workspace_service(session, user).identity())


@router.get("/workspace", response_model=ApiResponse[dict], summary="获取 V1.4 工作台投影")
async def get_workspace(
    planning_year: int,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
    version_id: str | None = None,
) -> ApiResponse[dict]:
    return success(
        await _workspace_service(session, user).get_workspace(planning_year, version_id=version_id)
    )


@router.get("/version-comparison/summary", response_model=ApiResponse[dict])
async def version_comparison_summary(
    planning_year: int,
    version_id: Annotated[str, Query(min_length=1)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _workspace_service(session, user).get_workspace(
        planning_year, version_id=version_id, comparison_summary=True,
    ))


@router.get(
    "/distributors",
    response_model=ApiResponse[list[dict]],
    summary="获取历史表经销商目录",
)
async def get_distributors(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[list[dict]]:
    if user.role not in {"owner", "lead", "admin", "management"}:
        raise HTTPException(status_code=403, detail="当前角色不能查看经销商目录")
    return success(
        await DistributorDirectoryService(session).list_distributors(user.dealer_sectors)
    )


@router.get(
    "/initiatives/{budget_id}/draft",
    response_model=ApiResponse[dict],
    summary="获取 Initiative 草稿",
)
async def get_initiative_draft(
    budget_id: int,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _workspace_service(session, user).get_draft(budget_id))


@router.get(
    "/initiatives/{budget_id}/product-history",
    response_model=ApiResponse[list[dict]],
    summary="获取当前项目业务线的产品层级历史数据",
)
async def get_product_history(
    budget_id: int,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
    dealer_id: Annotated[list[str] | None, Query()] = None,
) -> ApiResponse[list[dict]]:
    budget = await _workspace_service(session, user)._scoped_budget(budget_id, writable=False)
    if user.dealer_sectors is not None and budget.sector not in user.dealer_sectors:
        raise HTTPException(status_code=403, detail="当前角色无权查看该业务线经销商数据")
    if budget.sector not in {"PCMO", "CRTO", "B2B"}:
        return success([])
    repository = ReferenceRepository(session)
    directory = await repository.list_directory(sectors=(budget.sector,))
    selected = set(dealer_id or [])
    if not selected:
        return success([])
    active = [dealer for dealer in directory
              if distributor_status(dealer["distributor_status"]) == "active"]
    selected_codes = {str(dealer["distributor_code"]) for dealer in active
                      if dealer_identity(dealer) in selected}
    identities: dict[str, str] = {}
    for dealer in active:
        code = str(dealer["distributor_code"])
        if code not in selected_codes:
            continue
        identity = dealer_identity(dealer)
        if code in identities and identities[code] != identity:
            raise HTTPException(409, "经销商编码存在多个业务身份，无法安全计算产品层级占比")
        identities[code] = identity
    rows = await repository.list_product_history(budget.sector)
    result = []
    for row in rows:
        item = dict(row)
        matched_identity = identities.get(str(item["distributor_code"]))
        if matched_identity not in selected:
            continue
        item["dealerId"] = matched_identity
        for field in ("volume_2025", "c3_2025", "volume_2026", "c3_2026"):
            item[field] = float(item[field]) if item[field] is not None else None
        result.append(item)
    return success(result)


@router.put(
    "/initiatives/{budget_id}/draft",
    response_model=ApiResponse[dict],
    summary="整项保存 Initiative 草稿",
)
async def put_initiative_draft(
    budget_id: int,
    payload: InitiativeDraftUpdateDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(
        await _workspace_service(session, user).save_draft(budget_id, payload), msg="草稿已保存"
    )


@router.post(
    "/initiatives/{budget_id}/publish", response_model=ApiResponse[dict], summary="同步 Initiative"
)
async def publish_initiative(
    budget_id: int,
    payload: PublishDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(
        await _workspace_service(session, user).publish(budget_id, payload), msg="同步成功"
    )


@router.get(
    "/initiatives/{budget_id}/publications",
    response_model=ApiResponse[list[dict]],
    summary="获取 Initiative 同步历史",
)
async def get_publications(
    budget_id: int,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[list[dict]]:
    return success(await _workspace_service(session, user).publications(budget_id))


@router.put("/admin/budgets", response_model=ApiResponse[dict], summary="批量更新预算和 Owner")
async def put_admin_budgets(
    payload: AdminBudgetsUpdateDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _admin_service(session, user).update_budgets(payload))


@router.put(
    "/admin/budgets/{budget_id}", response_model=ApiResponse[dict], summary="编辑项目全部配置"
)
async def put_admin_budget(
    budget_id: int,
    payload: AdminBudgetEditDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _admin_service(session, user).edit_budget(budget_id, payload))


@router.delete(
    "/admin/budgets/{budget_id}", response_model=ApiResponse[dict], summary="删除项目及关联分配"
)
async def delete_admin_budget(
    budget_id: int,
    payload: AdminBudgetDeleteDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _admin_service(session, user).delete_budget(budget_id, payload))


@router.post("/admin/budgets", response_model=ApiResponse[dict], summary="初始化预算")
async def post_admin_budgets(
    payload: AdminBudgetsCreateDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _admin_service(session, user).create_budgets(payload))


@router.post(
    "/admin/budgets/import",
    response_model=ApiResponse[dict],
    summary="原子导入新增及修改的预算配置",
)
async def post_admin_budget_import(
    payload: AdminBudgetsImportDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _admin_service(session, user).import_budgets(payload))


@router.get("/admin/users", response_model=ApiResponse[dict], summary="查询人员权限列表")
async def get_admin_users(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
    email: Annotated[str | None, Query(max_length=255)] = None,
    name: Annotated[str | None, Query(max_length=255)] = None,
    role: Literal["owner", "lead", "management", "admin"] | None = None,
    department: Annotated[str | None, Query(max_length=32)] = None,
    sector: Literal["PCMO", "CRTO", "B2B", "OEM"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ApiResponse[dict]:
    return success(
        await _admin_service(session, user).list_users(
            email=email,
            name=name,
            role=role,
            department=department,
            sector=sector,
            limit=limit,
            offset=offset,
        )
    )


@router.post("/admin/users/import", response_model=ApiResponse[dict])
async def import_admin_users(
    payload: AdminUsersImportDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _admin_service(session, user).import_users(payload))


@router.post("/admin/users", response_model=ApiResponse[dict], summary="新增人员权限")
async def post_admin_user(
    payload: AdminUserDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _admin_service(session, user).create_user(payload))


@router.post("/admin/users/{user_id}/project-removal", response_model=ApiResponse[dict],
             summary="预览或移除人员部门下的跨版本项目")
async def remove_user_projects(
    user_id: int, payload: AdminUserProjectRemovalDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _admin_service(session, user).remove_user_projects(user_id, payload))


@router.put("/admin/users/{user_id}", response_model=ApiResponse[dict], summary="修改人员权限")
async def put_admin_user(
    user_id: int,
    payload: AdminUserUpdateDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _admin_service(session, user).update_user(user_id, payload))


@router.delete("/admin/users/{user_id}", response_model=ApiResponse[dict], summary="删除人员权限")
async def delete_admin_user(
    user_id: int,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _admin_service(session, user).delete_user(user_id))


@router.put("/admin/config", response_model=ApiResponse[dict], summary="更新组织目录等工作区配置")
async def put_admin_config(
    payload: AdminConfigDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[dict]:
    return success(await _admin_service(session, user).update_config(payload))


@router.get(
    "/my-initiatives",
    response_model=ApiResponse[MyWorkbenchVO],
    summary="获取当前用户的 Initiative 工作台",
)
async def get_my_initiatives(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
    initiative_keyword: Annotated[str | None, Query(max_length=255)] = None,
    resource_type_keyword: Annotated[str | None, Query(max_length=64)] = None,
    status_value: Annotated[int | None, Query(alias="status", ge=0, le=1)] = None,
) -> ApiResponse[MyWorkbenchVO]:
    service = _workbench_service(session, user)
    return success(
        await service.get_my_workbench(
            initiative_keyword=initiative_keyword,
            resource_type_keyword=resource_type_keyword,
            status_value=status_value,
        )
    )


@router.get(
    "/initiatives/{budget_id}/distributor-allocations",
    response_model=ApiResponse[list[DistributorAllocationVO]],
    summary="获取 Initiative 的经销商分配列表",
)
async def list_distributor_allocations(
    budget_id: int,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[list[DistributorAllocationVO]]:
    return success(await _workbench_service(session, user).list_distributor_allocations(budget_id))


@router.post(
    "/initiatives/{budget_id}/distributor-allocations",
    response_model=ApiResponse[DistributorAllocationVO],
    summary="新增 Initiative 的经销商分配",
)
async def create_distributor_allocation(
    budget_id: int,
    payload: DistributorAllocationCreateDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[DistributorAllocationVO]:
    return success(
        await _workbench_service(session, user).create_distributor_allocation(
            budget_id=budget_id,
            payload=payload,
        ),
        msg="新增成功",
    )


@router.patch(
    "/initiatives/{budget_id}/distributor-allocations/{allocation_id}",
    response_model=ApiResponse[DistributorAllocationVO],
    summary="修改 Initiative 的经销商分配",
)
async def update_distributor_allocation(
    budget_id: int,
    allocation_id: int,
    payload: DistributorAllocationUpdateDTO,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[DistributorAllocationVO]:
    return success(
        await _workbench_service(session, user).update_distributor_allocation(
            budget_id=budget_id,
            allocation_id=allocation_id,
            payload=payload,
        ),
        msg="修改成功",
    )


@router.delete(
    "/initiatives/{budget_id}/distributor-allocations/{allocation_id}",
    response_model=ApiResponse[None],
    summary="删除 Initiative 的经销商分配",
)
async def delete_distributor_allocation(
    budget_id: int,
    allocation_id: int,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[None]:
    await _workbench_service(session, user).delete_distributor_allocation(
        budget_id=budget_id,
        allocation_id=allocation_id,
    )
    return success(msg="删除成功")


@router.get(
    "/initiatives/{budget_id}/budget-summary",
    response_model=ApiResponse[InitiativeBudgetSummaryVO],
    summary="获取 Initiative 预算、已分配金额与未解释差额",
)
async def get_budget_summary(
    budget_id: int,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[InitiativeBudgetSummaryVO]:
    return success(await _workbench_service(session, user).get_budget_summary(budget_id))


@router.get(
    "/distributor-allocation-template",
    summary="下载经销商分配导入模板",
    response_class=StreamingResponse,
)
async def download_distributor_allocation_template(
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
    storage: Annotated[AzureBlobStorage, Depends(get_workbench_blob_storage)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> StreamingResponse:
    blob_name, data, content_type = await WorkbenchService.download_import_template(
        storage=storage,
        settings=settings,
    )
    return StreamingResponse(
        iter([data]),
        media_type=content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(blob_name)}",
        },
    )


@router.post(
    "/initiatives/{budget_id}/distributor-allocations/import",
    response_model=ApiResponse[DistributorImportVO],
    summary="批量导入 Initiative 的经销商分配",
)
async def import_distributor_allocations(
    budget_id: int,
    file: Annotated[UploadFile, File(description="经销商分配 .xlsx 文件")],
    settings: Annotated[Settings, Depends(get_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[WorkbenchUser, Depends(get_effective_workbench_user)],
) -> ApiResponse[DistributorImportVO]:
    return success(
        await _workbench_service(session, user).import_distributor_allocations(
            budget_id=budget_id,
            file=file,
            max_upload_bytes=settings.azure_blob_max_upload_bytes,
        ),
        msg="全部导入完成",
    )
