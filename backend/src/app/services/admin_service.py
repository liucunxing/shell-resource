import hashlib
import json

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.departments import departments
from app.core.history_policy import configured_investment_exchange_rate, configured_ytd_cutoff
from app.core.resource_access import (
    SECTORS,
    canonical_resource_key,
    configured_history_resources_by_department,
)
from app.dependencies.workbench_user import WorkbenchUser
from app.models.do.base import BaseDO
from app.models.do.budget import BudgetDO
from app.models.do.planning import PlanningVersionDO
from app.models.do.workspace import (
    UserPermissionDO,
    WorkspaceConfigDO,
)
from app.repositories.admin_repository import AdminRepository
from app.schemas.dto.organization_catalog import OrganizationCatalog
from app.schemas.dto.workbench import (
    AdminBudgetCreateItemDTO,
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
)
from app.services.planning_service import PlanningService
from app.services.workspace_service import WorkspaceService


class AdminService(WorkspaceService):
    def __init__(self, session: AsyncSession, user: WorkbenchUser) -> None:
        super().__init__(session, user)
        self.admin_repository = AdminRepository(session)

    def _admin(self) -> None:
        if self.user.role != "admin" or self.user.preview_actor_email:
            raise HTTPException(status_code=403, detail="仅管理员可维护配置")

    @staticmethod
    def _user_record(item: UserPermissionDO, has_initiatives: bool = False) -> dict:
        return {
            "id": item.id,
            "email": item.email,
            "display_name": item.display_name,
            "role": item.role,
            "department": departments(item.department),
            "sector": list(item.sector or []),
            "enabled": item.enabled,
            "has_initiatives": has_initiatives,
            "affiliation_sector": item.affiliation_sector,
            "affiliation_department": item.affiliation_department,
            "history_resources": item.history_resources,
        }

    async def list_users(
        self,
        *,
        email: str | None,
        name: str | None,
        role: str | None,
        department: str | None,
        sector: str | None,
        limit: int,
        offset: int,
    ) -> dict:
        self._admin()
        rows, total, users = await self.admin_repository.list_users(
            email=email,
            name=name,
            role=role,
            department=department.strip().upper() if department else None,
            sector=sector,
            limit=limit,
            offset=offset,
        )
        lead_sectors: dict[str, set[str]] = {}
        for lead in users:
            if lead.enabled and lead.role == "lead":
                for lead_department in departments(lead.department):
                    lead_sectors.setdefault(lead_department, set()).update(lead.sector or [])
        return {
            "revision": self._users_revision(users),
            "items": [self._user_record(item, has_budget) for item, has_budget in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
            "lead_sectors_by_department": {
                department: sorted(sectors) for department, sectors in lead_sectors.items()
            },
        }

    async def users_revision(self) -> str:
        users = (await self.session.scalars(
            select(UserPermissionDO).order_by(UserPermissionDO.id)
        )).all()
        return self._users_revision(list(users))

    @classmethod
    def _users_revision(cls, users: list[UserPermissionDO]) -> str:
        return hashlib.sha256(json.dumps(
            [cls._user_record(user) for user in sorted(users, key=lambda item: item.id)],
            sort_keys=True,
            ensure_ascii=False, separators=(",", ":"),
        ).encode()).hexdigest()

    @staticmethod
    def _uncovered_owner_scopes(users: list[UserPermissionDO]) -> set[tuple[str, str, str]]:
        covered = {
            (department, sector)
            for lead in users if lead.enabled and lead.role == "lead"
            for department in departments(lead.department) for sector in lead.sector or []
        }
        return {
            (owner.email.strip().lower(), department, sector)
            for owner in users if owner.enabled and owner.role == "owner"
            for department in departments(owner.department) for sector in owner.sector or []
            if (department, sector) not in covered
        }

    @staticmethod
    def _validate_assigned_user_fields(
        user: UserPermissionDO, payload: AdminUserDTO, *, row: int | None = None,
    ) -> None:
        identity_unchanged = payload.email == user.email.strip().lower() and all(
            getattr(payload, field) == getattr(user, field)
            for field in ("display_name", "role")
        )
        if identity_unchanged:
            return
        prefix = f"第 {row} 行，" if row is not None else ""
        raise HTTPException(
            409, f"{prefix}该用户当前已有 Initiative 预算事项，账号、姓名、角色已锁定",
        )

    @staticmethod
    def _validate_assigned_budget_scopes(
        payload: AdminUserDTO, assigned: set[tuple[str, str]], *, row: int | None = None,
    ) -> None:
        prefix = f"第 {row} 行，" if row is not None else ""
        if not payload.enabled and assigned:
            raise HTTPException(409, f"{prefix}不能停用仍有本人项目的用户，请先移除项目")
        missing_departments = sorted(
            {department for department, _ in assigned} - set(payload.department)
        )
        if missing_departments:
            raise HTTPException(
                409, f"{prefix}不能移除仍有项目的部门（{'、'.join(missing_departments)}）",
            )
        if payload.role in {"lead", "owner"}:
            missing_sectors = sorted({sector for _, sector in assigned}.difference(payload.sector))
            if missing_sectors:
                raise HTTPException(
                    409, f"{prefix}不能移除仍有本人项目的业务线（{'、'.join(missing_sectors)}）",
                )

    async def import_users(self, payload: AdminUsersImportDTO) -> dict:
        self._admin()
        try:
            config = await self._locked_config()
            catalog = None
            users = list((await self.session.scalars(
                select(UserPermissionDO).order_by(UserPermissionDO.id).with_for_update()
                .execution_options(populate_existing=True)
            )).all())
            if self._users_revision(users) != payload.expected_revision:
                raise HTTPException(409, "人员配置已变化，请刷新后重新预览")
            by_email = {user.email.strip().lower(): user for user in users}
            if len(by_email) != len(users):
                raise HTTPException(409, "现有人员邮箱存在重复，请先处理冲突后导入")
            # A partial import must not be blocked by unrelated legacy gaps;
            # it still cannot create a new gap or remove existing lead coverage.
            previous_gaps = self._uncovered_owner_scopes(users)
            assigned_by_email, active_by_email = (
                await self.admin_repository.assigned_budget_scope_sets_by_email([
                item.email for item in payload.items if item.email in by_email
                ])
            )
            created, updated = 0, 0
            audit_changes = []
            for index, item in enumerate(payload.items, 2):
                user = by_email.get(item.email)
                if (user is None or set(item.department) - set(departments(user.department))
                        or item.affiliation_department != user.affiliation_department):
                    if catalog is None:
                        catalog = await self.repository.organization_catalog(config)
                    self._validate_user_catalog(catalog, item, user)
                before = self._user_record(user) if user else None
                assigned = assigned_by_email.get(item.email, set())
                if user and assigned:
                    self._validate_assigned_user_fields(user, item, row=index)
                    self._validate_assigned_budget_scopes(
                        item, active_by_email.get(item.email, set()), row=index,
                    )
                if user is None:
                    user = UserPermissionDO(**item.model_dump())
                    self.session.add(user)
                    users.append(user)
                    created += 1
                else:
                    for key, value in item.model_dump().items():
                        setattr(user, key, value)
                    updated += before != self._user_record(user)
                audit_changes.append((user, before))
            if not any(user.enabled and user.role == "admin" for user in users):
                raise HTTPException(422, "至少保留一名启用的管理员")
            new_gaps = self._uncovered_owner_scopes(users) - previous_gaps
            if new_gaps:
                email, department, sector = sorted(new_gaps)[0]
                raise HTTPException(
                    422, f"导入将使 {email} 的 {department} / {sector} 缺少启用的部门负责人",
                )
            await self.session.flush()
            for user, before in audit_changes:
                self.repository.add_log(0, "USER_IMPORT", self.user.email, before,
                                        self._user_record(user), f"导入人员：{user.email}")
            result = {
                "created": created, "updated": updated, "total": len(payload.items),
                "revision": (
                    payload.expected_revision if payload.preview else self._users_revision(users)
                ),
            }
            if payload.preview:
                await self.session.rollback()
            else:
                await self.session.commit()
            return result
        except IntegrityError as exc:
            await self.session.rollback()
            raise HTTPException(409, "用户邮箱存在冲突，请刷新后重试") from exc
        except Exception:
            await self.session.rollback()
            raise

    async def create_user(self, payload: AdminUserDTO) -> dict:
        self._admin()
        try:
            catalog = await self.locked_catalog()
            self._validate_user_catalog(catalog, payload, None)
            if await self.admin_repository.user_by_email(payload.email):
                raise HTTPException(status_code=409, detail="邮箱已存在")
            await self._validate_department_sector_coverage(payload)
            user = UserPermissionDO(**payload.model_dump())
            self.admin_repository.add(user)
            await self.session.flush()
            self.repository.add_log(
                0,
                "USER_CREATE",
                self.user.email,
                None,
                self._user_record(user),
                note=f"新增人员：{user.email}",
            )
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise HTTPException(status_code=409, detail="邮箱已存在") from exc
        except Exception:
            await self.session.rollback()
            raise
        return self._user_record(user)

    async def remove_user_projects(
        self, user_id: int, payload: AdminUserProjectRemovalDTO,
    ) -> dict:
        self._admin()
        try:
            await self._locked_config()
            user = await self.admin_repository.locked_user(user_id)
            if user is None:
                raise HTTPException(404, "人员不存在")
            if payload.scope != "authorization" and not set(payload.departments).issubset(
                departments(user.department)
            ):
                raise HTTPException(409, "人员授权部门已变化，请刷新后重试")
            budgets = list(await self.session.scalars(
                select(BudgetDO).where(
                    func.lower(func.trim(BudgetDO.owner_email)) == user.email.strip().lower(),
                    (BudgetDO.id.is_not(None) if payload.scope == "authorization"
                     else BudgetDO.department.in_(payload.departments)),
                    BudgetDO.planning_version_id.is_not(None),
                    BudgetDO.deleted_at.is_(None),
                    BudgetDO.planning_version_id.in_(
                        select(PlanningVersionDO.id).where(PlanningVersionDO.deleted_at.is_(None))
                    ),
                ).order_by(BudgetDO.id)
            ))
            owned = [budget for budget in budgets if
                     (budget.owner_email or "").strip().lower() == user.email.strip().lower()]
            sources = [budget for budget in owned if budget.id in payload.project_ids
                       and budget.planning_version_id == payload.version_id]
            if len(sources) != len(payload.project_ids):
                raise HTTPException(409, "项目负责人、部门或版本已变化，请刷新后重试")
            if payload.scope == "authorization":
                targets = [b for b in owned if not payload.proposed_enabled
                           or b.department not in (payload.proposed_departments or [])
                           or b.sector not in (payload.proposed_sectors or [])]
            elif payload.scope == "department_all":
                targets = owned
            elif payload.scope == "all":
                if any(not budget.initiative_key for budget in sources):
                    raise HTTPException(409, "部分项目缺少跨版本标识，请仅移除当前版本")
                keys = {(budget.initiative_key, budget.department) for budget in sources}
                targets = [budget for budget in owned
                           if (budget.initiative_key, budget.department) in keys]
            else:
                targets = sources
            version_ids = sorted({payload.version_id} | {
                budget.planning_version_id for budget in targets if budget.planning_version_id
            })
            versions = list(await self.session.scalars(
                select(PlanningVersionDO).where(PlanningVersionDO.id.in_(version_ids))
                .order_by(PlanningVersionDO.id).with_for_update().execution_options(populate_existing=True)
            ))
            by_id = {version.id: version for version in versions}
            if len(by_id) != len(version_ids):
                raise HTTPException(409, "部分历史版本不可用，无法安全执行跨版本移除")
            version = by_id[payload.version_id]
            PlanningService.check_revision(version, payload.expected_revision)
            planning = PlanningService(self.session, self.user)
            _, _, histories = await self.repository.projection_rows(
                [budget.id for budget in targets], include_drafts=False,
            )
            states = await planning.states_for(targets)
            saves = await self.repository.latest_draft_save_revisions([b.id for b in targets])
            publications = {item.id: item for history in histories.values() for item in history}
            workflow_by_id = {
                b.id: planning._workflow_projection(
                    b, by_id[b.planning_version_id], states.get(b.id),
                    publications.get(states[b.id].publication_id or 0) if b.id in states else None,
                    saves.get(b.id),
                ) for b in targets if b.planning_version_id is not None
            }

            def status(budget: BudgetDO) -> str:
                workflow = workflow_by_id[budget.id]
                if workflow["confirmed"]:
                    return "已确认"
                if workflow["submitted"]:
                    return "已提交 · 待确认"
                if workflow["requiresResubmission"]:
                    return "待重新提交"
                return "已保存" if workflow["hasSavedDraft"] else "未开始"

            data = [{"id": budget.id, "name": budget.initiative_name,
                     "department": budget.department, "sector": budget.sector,
                     "versionId": budget.planning_version_id,
                     "versionName": by_id[budget.planning_version_id].name,
                     "versionRemoved": by_id[budget.planning_version_id].deleted_at is not None,
                     "enabled": budget.enabled, "status": status(budget),
                     "revision": budget.revision,
                     "versionRevision": by_id[budget.planning_version_id].revision}
                    for budget in targets if budget.planning_version_id is not None]
            snapshot_data = data if payload.scope != "authorization" else {
                "items": data, "departments": payload.proposed_departments,
                "sectors": payload.proposed_sectors, "enabled": payload.proposed_enabled,
                "previous_departments": departments(user.department),
                "previous_sectors": list(user.sector or []), "previous_enabled": user.enabled,
            }
            snapshot = hashlib.sha256(json.dumps(snapshot_data, sort_keys=True, ensure_ascii=False,
                                                  separators=(",", ":")).encode()).hexdigest()
            if not payload.preview and payload.snapshot != snapshot:
                raise HTTPException(409, "项目或版本已变化，请重新预览")
            if not payload.preview:
                await planning.remove_projects(by_id, targets, "人员授权中确认移除项目")
                result_version = {"id": version.id, "revision": version.revision}
                await self.session.commit()
            else:
                result_version = {"id": version.id, "revision": version.revision}
                await self.session.rollback()
            return {"items": data, "snapshot": snapshot, "version": result_version}
        except Exception:
            await self.session.rollback()
            raise

    async def update_user(self, user_id: int, payload: AdminUserUpdateDTO) -> dict:
        self._admin()
        try:
            catalog = await self.locked_catalog()
            assignments = payload.assignments
            planning = PlanningService(self.session, self.user)
            version = None
            if assignments:
                version = await planning.version(assignments.version_id, lock=True)
                planning.check_revision(version, assignments.expected_revision)
            user = await self.admin_repository.locked_user(user_id)
            if user is None:
                raise HTTPException(status_code=404, detail="人员不存在")
            self._validate_user_catalog(catalog, payload, user)
            assigned_by_email, active_by_email = (
                await self.admin_repository.assigned_budget_scope_sets_by_email([user.email])
            )
            assigned = assigned_by_email.get(user.email.strip().lower(), set())
            if assigned:
                self._validate_assigned_user_fields(user, payload)
            duplicate = await self.admin_repository.user_by_email(payload.email)
            if duplicate is not None and duplicate.id != user.id:
                raise HTTPException(status_code=409, detail="邮箱已存在")
            await self._validate_department_sector_coverage(
                payload, replacing_user_id=user.id, previous_department=user.department
            )
            if (user.enabled and user.role == "admin"
                    and (not payload.enabled or payload.role != "admin")):
                await self._require_other_admin(user.id)
            before = self._user_record(user)
            for field, value in payload.model_dump(exclude={"assignments"}).items():
                setattr(user, field, value)
            if assignments and version:
                await self.session.flush()
                for transfer in assignments.transfers:
                    budget = await self.admin_repository.locked_budget(transfer.budget_id)
                    if budget is None or budget.planning_version_id != version.id:
                        raise HTTPException(409, "项目不属于当前规划版本")
                    previous_owner = (budget.owner_email or "").strip().lower()
                    next_owner = transfer.owner_email.lower()
                    if user.email.lower() not in {previous_owner, next_owner}:
                        raise HTTPException(422, "只能调整该用户负责的项目")
                    if previous_owner == next_owner:
                        continue
                    owner = await self._owner(next_owner, budget.department)
                    if (owner.role not in {"owner", "lead"}
                            or budget.sector not in (owner.sector or [])):
                        raise HTTPException(422, "接任负责人未获授权当前项目")
                    budget.owner_email = owner.email
                    budget.revision += 1
                    budget.status = 0
                    await planning.invalidate_project_confirmations(
                        version, budget, "人员权限中调整项目负责人",
                    )
                    self.repository.add_log(budget.id, "OWNER_TRANSFER", self.user.email,
                                            {"ownerId": previous_owner}, {"ownerId": next_owner})
                if assigned:
                    # The transfer changes which scopes this user must retain.
                    await self.session.flush()
                    assigned_by_email, active_by_email = (
                        await self.admin_repository.assigned_budget_scope_sets_by_email(
                            [user.email],
                        )
                    )
                    assigned = assigned_by_email.get(user.email, set())
            self._validate_assigned_budget_scopes(
                payload, active_by_email.get(user.email.strip().lower(), set()),
            )
            after = self._user_record(user)
            if before != after:
                self.repository.add_log(
                    0,
                    "USER_UPDATE",
                    self.user.email,
                    before,
                    after,
                    note=f"修改人员：{before['email']}",
                )
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise HTTPException(status_code=409, detail="邮箱已存在") from exc
        except Exception:
            await self.session.rollback()
            raise
        return self._user_record(user)

    async def _validate_department_sector_coverage(
        self,
        payload: AdminUserDTO | UserPermissionDO,
        *,
        replacing_user_id: int | None = None,
        previous_department: list[str] | None = None,
        include_payload: bool = True,
    ) -> None:
        """Ensure every enabled Owner sector is covered by an enabled Lead in that department."""
        affected_departments = set(payload.department) | set(departments(previous_department))
        for department in sorted(affected_departments):
            users = list(await self.admin_repository.locked_enabled_users_by_department(department))
            existing_uncovered = self._uncovered_owner_scopes(users)
            if replacing_user_id is not None:
                users = [user for user in users if user.id != replacing_user_id]
            if include_payload and payload.enabled and department in payload.department:
                users.append(
                    UserPermissionDO(
                        email=payload.email,
                        display_name=payload.display_name,
                        role=payload.role,
                        department=payload.department,
                        sector=payload.sector,
                        enabled=True,
                    )
                )
            lead_sectors = {
                sector for user in users if user.role == "lead" for sector in (user.sector or [])
            }
            for owner in (user for user in users if user.role == "owner"):
                uncovered = sorted(set(owner.sector or []) - lead_sectors)
                if owner.id != replacing_user_id and owner.email != payload.email:
                    uncovered = [sector for sector in uncovered if (
                        owner.email.strip().lower(), department, sector
                    ) not in existing_uncovered]
                if uncovered:
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            f"部门 {department} 的 Owner 业务线 {', '.join(uncovered)} "
                            "未被任何启用的部门负责人覆盖"
                        ),
                    )

    async def _require_other_admin(self, user_id: int) -> None:
        other = await self.session.scalar(select(UserPermissionDO.id).where(
            UserPermissionDO.id != user_id,
            UserPermissionDO.role == "admin",
            UserPermissionDO.enabled.is_(True),
        ).limit(1))
        if other is None:
            raise HTTPException(422, "至少保留一名启用的管理员")

    async def delete_user(self, user_id: int) -> dict:
        self._admin()
        try:
            await self._locked_config()
            user = await self.admin_repository.locked_user(user_id)
            if user is None:
                raise HTTPException(status_code=404, detail="人员不存在")
            if await self.admin_repository.user_has_budgets(user.email):
                raise HTTPException(
                    status_code=409,
                    detail="该用户当前已有 Initiative 预算事项，不可修改或删除。",
                )
            if user.role == "lead" and user.enabled and user.department:
                await self._validate_department_sector_coverage(
                    user,
                    replacing_user_id=user.id,
                    previous_department=user.department,
                    include_payload=False,
                )
            if user.enabled and user.role == "admin":
                await self._require_other_admin(user.id)
            before = self._user_record(user)
            await self.session.delete(user)
            self.repository.add_log(
                0,
                "USER_DELETE",
                self.user.email,
                before,
                None,
                note=f"删除人员：{before['email']}",
            )
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return {"deleted_id": user_id}

    async def locked_catalog(self) -> OrganizationCatalog:
        return await self.repository.organization_catalog(await self._locked_config())

    @staticmethod
    def budget_resource_key(
        catalog: OrganizationCatalog, item: AdminBudgetCreateItemDTO, previous: BudgetDO | None,
    ) -> str:
        if item.sector not in SECTORS:
            raise HTTPException(422, "业务线必须为 PCMO、CRTO、B2B 或 OEM")
        if not catalog.allows("departments", item.department, previous.department
                              if previous else None):
            raise HTTPException(422, "部门不存在或已移除")
        if previous and canonical_resource_key(previous.resource_type) == item.resourceType:
            # Retain the original storage key when only other budget fields changed.
            return previous.resource_type
        if not catalog.allows("resources", item.resourceType):
            raise HTTPException(422, "资源大类不存在或已移除")
        return item.resourceType

    @staticmethod
    def _validate_user_catalog(
        catalog: OrganizationCatalog, payload: AdminUserDTO, previous: UserPermissionDO | None,
    ) -> None:
        prior = set(departments(previous.department)) if previous else set()
        if any(not catalog.allows("departments", dep) for dep in set(payload.department) - prior):
            raise HTTPException(422, "授权部门不存在或已移除")
        if payload.affiliation_department and not catalog.allows(
            "departments", payload.affiliation_department,
            previous.affiliation_department if previous else None,
        ):
            raise HTTPException(422, "所属部门不存在或已移除")

    async def _owner(self, email: str, department: str) -> UserPermissionDO:
        owners = await self.admin_repository.owners(email.strip().lower(), department)
        if len(owners) != 1:
            raise HTTPException(status_code=422, detail="Owner 不存在、未启用或部门不匹配")
        return owners[0]

    async def _locked_config(self) -> WorkspaceConfigDO:
        config = await self.admin_repository.locked_config()
        if config is None:
            try:
                async with self.session.begin_nested():
                    config = WorkspaceConfigDO(id=1, revision=0)
                    self.admin_repository.add(config)
                    await self.session.flush()
            except IntegrityError:
                config = await self.admin_repository.locked_config()
        if config is None:
            raise HTTPException(status_code=409, detail="配置初始化冲突，请重试")
        return config

    async def update_budgets(self, payload: AdminBudgetsUpdateDTO) -> dict:
        self._admin()
        if len({item.id for item in payload.items}) != len(payload.items):
            raise HTTPException(status_code=422, detail="预算 ID 不可重复")
        try:
            budgets = []
            for item in sorted(payload.items, key=lambda item: item.id):
                budget = await self.admin_repository.locked_budget(item.id)
                if budget is None:
                    raise HTTPException(status_code=422, detail="预算不存在")
                self._require_legacy_budget(budget)
                owner = await self._owner(item.ownerId, budget.department)
                if budget.revision != item.expected_revision:
                    raise HTTPException(status_code=409, detail="预算已被修改，请刷新后重试")
                budgets.append((budget, item, owner))
            updated = 0
            for budget, item, owner in budgets:
                if budget.plan_budget_amount == item.budget and budget.owner_email == owner.email:
                    continue
                before = {"budget": float(budget.plan_budget_amount), "ownerId": budget.owner_email}
                budget.plan_budget_amount = item.budget
                budget.owner_email = owner.email
                budget.revision += 1
                budget.status = 0
                updated += 1
                self.repository.add_log(
                    budget.id,
                    "ADMIN_UPDATE",
                    self.user.email,
                    before,
                    {"budget": float(item.budget), "ownerId": owner.email},
                )
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return {"updated_count": updated}

    @staticmethod
    def _require_legacy_budget(budget: BudgetDO) -> None:
        if budget.planning_version_id:
            raise HTTPException(status_code=409, detail="请在规划版本的项目配置中修改")

    @staticmethod
    def _entity_snapshot(entity: BaseDO) -> dict:
        return dict(json.loads(json.dumps(
            {column.name: getattr(entity, column.name) for column in entity.__table__.columns},
            default=str,
        )))

    async def edit_budget(self, budget_id: int, payload: AdminBudgetEditDTO) -> dict:
        self._admin()
        try:
            catalog = await self.locked_catalog()
            budget = await self.admin_repository.locked_budget(budget_id)
            if budget is None:
                raise HTTPException(status_code=404, detail="预算不存在或已删除")
            self._require_legacy_budget(budget)
            if budget.revision != payload.expected_revision:
                raise HTTPException(status_code=409, detail="项目已被修改，请刷新后重试")
            resource_type = self.budget_resource_key(catalog, payload, budget)
            if await self.admin_repository.business_key_exists(
                budget.planning_year, payload.sector, payload.department,
                resource_type, payload.name, exclude_id=budget.id,
            ):
                raise HTTPException(
                    status_code=409, detail="同年度、部门、Sector 和资源类型下 Initiative 已存在"
                )
            owner = await self._owner(payload.ownerId, payload.department)
            before = self._entity_snapshot(budget)
            budget.initiative_name = payload.name
            budget.sector = payload.sector
            budget.department = payload.department
            budget.resource_type = resource_type
            budget.owner_email = owner.email
            budget.plan_budget_amount = payload.budget
            budget.revision += 1
            budget.status = 0
            await self.admin_repository.sync_allocation_metadata(budget)
            await self.session.flush()
            await self.session.refresh(budget)
            self.repository.add_log(
                budget.id, "ADMIN_EDIT", self.user.email, before,
                self._entity_snapshot(budget),
                note=f"编辑项目：{budget.initiative_name}；保留分配，需重新同步",
            )
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return {"updated_id": budget_id}

    async def delete_budget(self, budget_id: int, payload: AdminBudgetDeleteDTO) -> dict:
        self._admin()
        try:
            await self._locked_config()
            budget = await self.admin_repository.locked_budget(budget_id)
            if budget is None:
                raise HTTPException(status_code=404, detail="预算不存在或已删除")
            self._require_legacy_budget(budget)
            if budget.revision != payload.expected_revision:
                raise HTTPException(status_code=409, detail="项目已被修改，请刷新后重试")
            rows = await self.repository.rows_for(budget_id)
            other = await self.repository.other_for(budget_id)
            publications = await self.repository.publications_for(budget_id)
            snapshot = {
                "budget": self._entity_snapshot(budget),
                "allocations": [self._entity_snapshot(row) for row in rows],
                "other_budgets": [self._entity_snapshot(row) for row in other],
                "publications": [self._entity_snapshot(row) for row in publications],
            }
            self.repository.add_log(
                budget_id, "ADMIN_DELETE", self.user.email, snapshot, None,
                note=f"删除项目：{budget.initiative_name}；已记录删除前快照",
            )
            await self.admin_repository.delete_budget(budget)
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return {"deleted_id": budget_id}

    async def create_budgets(self, payload: AdminBudgetsCreateDTO) -> dict:
        self._admin()
        try:
            # A single configuration row serializes this small admin batch.
            catalog = await self.locked_catalog()
            entities = []
            keys = set()
            for item in payload.items:
                resource_type = self.budget_resource_key(catalog, item, None)
                key = (item.sector, item.department, resource_type, item.name)
                if key in keys or await self.admin_repository.business_key_exists(
                    payload.planning_year,
                    item.sector,
                    item.department,
                    resource_type,
                    item.name,
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="同年度、部门、Sector 和资源类型下 Initiative 已存在",
                    )
                keys.add(key)
                owner = await self._owner(item.ownerId, item.department)
                entities.append(
                    BudgetDO(
                        planning_year=payload.planning_year,
                        sector=item.sector,
                        department=item.department,
                        resource_type=resource_type,
                        initiative_name=item.name,
                        plan_budget_amount=item.budget,
                        allocate_budget_amount=0,
                        status=0,
                        input_source="ADMIN",
                        owner_email=owner.email,
                        revision=0,
                    )
                )
            self.admin_repository.add_budgets(entities)
            await self.session.flush()
            for budget in entities:
                self.repository.add_log(
                    budget.id,
                    "ADMIN_CREATE",
                    self.user.email,
                    None,
                    {"budget": float(budget.plan_budget_amount), "ownerId": budget.owner_email},
                )
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return {"created_count": len(entities)}

    async def import_budgets(self, payload: AdminBudgetsImportDTO) -> dict:
        """Validate and apply mixed create/update rows in one transaction."""
        self._admin()
        try:
            # Serialize mixed imports so business-key checks and inserts remain atomic.
            catalog = await self.locked_catalog()
            updates = []
            for item in sorted(payload.updates, key=lambda value: value.id):
                budget = await self.admin_repository.locked_budget(item.id)
                if budget is None:
                    raise HTTPException(status_code=422, detail="预算不存在")
                self._require_legacy_budget(budget)
                if budget.planning_year != payload.planning_year:
                    raise HTTPException(status_code=422, detail="预算不属于当前规划年度")
                owner = await self._owner(item.ownerId, budget.department)
                if budget.revision != item.expected_revision:
                    raise HTTPException(status_code=409, detail="预算已被修改，请刷新后重试")
                updates.append((budget, item, owner))

            entities = []
            keys = set()
            for create_item in payload.creates:
                resource_type = self.budget_resource_key(catalog, create_item, None)
                key = (
                    create_item.sector, create_item.department,
                    resource_type, create_item.name,
                )
                if key in keys or await self.admin_repository.business_key_exists(
                    payload.planning_year,
                    create_item.sector,
                    create_item.department,
                    resource_type,
                    create_item.name,
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="同年度、部门、Sector 和资源类型下 Initiative 已存在",
                    )
                keys.add(key)
                owner = await self._owner(create_item.ownerId, create_item.department)
                entities.append(
                    BudgetDO(
                        planning_year=payload.planning_year,
                        sector=create_item.sector,
                        department=create_item.department,
                        resource_type=resource_type,
                        initiative_name=create_item.name,
                        plan_budget_amount=create_item.budget,
                        allocate_budget_amount=0,
                        status=0,
                        input_source="ADMIN_IMPORT",
                        owner_email=owner.email,
                        revision=0,
                    )
                )

            updated = 0
            for budget, item, owner in updates:
                if budget.plan_budget_amount == item.budget and budget.owner_email == owner.email:
                    continue
                before = {"budget": float(budget.plan_budget_amount), "ownerId": budget.owner_email}
                budget.plan_budget_amount = item.budget
                budget.owner_email = owner.email
                budget.revision += 1
                budget.status = 0
                updated += 1
                self.repository.add_log(
                    budget.id,
                    "ADMIN_UPDATE",
                    self.user.email,
                    before,
                    {"budget": float(item.budget), "ownerId": owner.email},
                )

            self.admin_repository.add_budgets(entities)
            await self.session.flush()
            for budget in entities:
                self.repository.add_log(
                    budget.id,
                    "ADMIN_CREATE",
                    self.user.email,
                    None,
                    {"budget": float(budget.plan_budget_amount), "ownerId": budget.owner_email},
                )
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return {"updated_count": updated, "created_count": len(entities)}

    async def update_config(self, payload: AdminConfigDTO) -> dict:
        self._admin()
        if payload.historyInvestmentExchangeRate is not None:
            raise HTTPException(422, "历史费用源数据已是美元，不支持设置历史投资汇率")
        try:
            config = await self._locked_config()
            if config.revision != payload.expected_revision:
                raise HTTPException(status_code=409, detail="配置已被修改，请刷新后重试")
            previous_catalog = await self.repository.organization_catalog(config)
            catalog = previous_catalog
            if payload.organizationCatalog is not None:
                try:
                    catalog = payload.organizationCatalog.keep_removed_keys(previous_catalog)
                except ValidationError as exc:
                    raise HTTPException(422, "编码或名称与已移除的目录项重复") from exc
                config.reference = {**config.reference, "organizationCatalog": catalog.model_dump()}
            previous_resource_mapping = config.department_resources
            previous_history_mapping = configured_history_resources_by_department(config.reference)
            history_mapping = previous_history_mapping
            previous_ytd_month = configured_ytd_cutoff(config.reference)
            previous_colors = config.reference.get("displaySettings", {}).get("legendColors", {})
            if payload.budgetReasons is not None:
                ids = [reason["id"] for reason in payload.budgetReasons]
                used = await self.admin_repository.used_reason_ids()
                if used - set(ids):
                    raise HTTPException(status_code=422, detail="仍被预算行使用的原因不能删除")
                previous = {item["id"]: item.get("label", "") for item in config.budget_reasons}
                if any(
                    item["id"] in used and item["label"] != previous.get(item["id"], item["label"])
                    for item in payload.budgetReasons
                ):
                    raise HTTPException(
                        status_code=422, detail="已使用的预留原因不能改名，可停用后新增"
                    )
                config.budget_reasons = payload.budgetReasons
                config.budget_reason_version += 1
            if payload.guide is not None:
                config.guide = {
                    "text": payload.guide["text"],
                    "version": config.guide.get("version", 0) + 1,
                }
            if payload.departmentResources is not None:
                for key in payload.departmentResources:
                    department = key.split("|")[-1]
                    if (key not in previous_resource_mapping
                            and not catalog.allows("departments", department)):
                        raise HTTPException(422, "历史费用配置的部门不存在或已移除")
                config.department_resources = payload.departmentResources
            if payload.historyResourcesByDepartment is not None:
                department_keys = {entry.key for entry in catalog.departments}
                if set(payload.historyResourcesByDepartment) - department_keys:
                    raise HTTPException(422, "历史费用权限的部门不存在")
                history_mapping = payload.historyResourcesByDepartment
                config.reference = {
                    **config.reference, "historyResourcesByDepartment": history_mapping,
                }
            if payload.roleResources is not None:
                config.role_resources = payload.roleResources
            if payload.healthThresholds is not None:
                config.health_thresholds = payload.healthThresholds
            if payload.ytdCutoffMonth is not None:
                display_settings = dict(config.reference.get("displaySettings", {}))
                display_settings["ytdCutoffMonth"] = payload.ytdCutoffMonth
                config.reference = {**config.reference, "displaySettings": display_settings}
            if payload.legendColors is not None:
                display_settings = dict(config.reference.get("displaySettings", {}))
                display_settings["legendColors"] = payload.legendColors
                config.reference = {**config.reference, "displaySettings": display_settings}
            config.revision += 1
            result = {
                "organizationCatalog": catalog.model_dump(),
                "revision": config.revision,
                "budgetReasons": config.budget_reasons,
                "budgetReasonVersion": config.budget_reason_version,
                "departmentResources": config.department_resources,
                "historyResourcesByDepartment": history_mapping,
                "roleResources": config.role_resources,
                "healthThresholds": config.health_thresholds,
                "ytdCutoffMonth": configured_ytd_cutoff(config.reference),
                "historyInvestmentExchangeRate": configured_investment_exchange_rate(
                    config.reference,
                ),
                "guide": config.guide,
                "reference": config.reference,
                "legendColors": config.reference.get("displaySettings", {}).get("legendColors", {}),
            }
            before: dict = {}
            after: dict = {"revision": config.revision}
            notes = []
            if payload.organizationCatalog is not None:
                before["organizationCatalog"] = previous_catalog.model_dump()
                after["organizationCatalog"] = catalog.model_dump()
                notes.append("更新部门和资源大类")
            if payload.legendColors is not None:
                before["legendColors"] = previous_colors
                after["legendColors"] = payload.legendColors
                notes.append("更新颜色图例")
            if payload.departmentResources is not None:
                before["departmentResources"] = previous_resource_mapping
                after["departmentResources"] = config.department_resources
                notes.append("更新历史资源列权限")
            if payload.historyResourcesByDepartment is not None:
                before["historyResourcesByDepartment"] = previous_history_mapping
                after["historyResourcesByDepartment"] = history_mapping
                notes.append("更新部门历史费用权限")
            if payload.ytdCutoffMonth is not None:
                before["ytdCutoffMonth"] = previous_ytd_month
                after["ytdCutoffMonth"] = payload.ytdCutoffMonth
                notes.append("更新 YTD 展示截止月份（不代表源数据覆盖）")
            self.repository.add_log(
                0,
                "CONFIG_UPDATE",
                self.user.email,
                before or None,
                after,
                "；".join(notes) or None,
            )
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return result
