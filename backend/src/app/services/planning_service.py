"""Versioned planning, immutable submissions and atomic department decisions."""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import Table, and_, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timestamps import iso_timestamp
from app.dependencies.workbench_user import WorkbenchUser
from app.models.do.budget import BudgetDO
from app.models.do.planning import InitiativeWorkflowDO, PlanningVersionDO
from app.models.do.workspace import WorkspacePublicationDO
from app.repositories.workspace_repository import WorkspaceRepository
from app.schemas.dto.organization_catalog import OrganizationCatalog
from app.schemas.dto.planning import (
    DepartmentActionDTO,
    PlanningVersionClearDraftsDTO,
    PlanningVersionCreateDTO,
    PlanningVersionDeleteDTO,
    PlanningVersionReleaseDTO,
    PlanningVersionUpdateDTO,
    VersionInitiativeDTO,
    VersionInitiativesImportDTO,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def version_view(version: PlanningVersionDO) -> dict:
    return {
        "id": version.id,
        "name": version.name,
        "createdBy": version.created_by,
        "planningYear": version.planning_year,
        "sourceVersionId": version.source_version_id,
        "published": version.published,
        "open": version.open,
        "revision": version.revision,
    }


class PlanningService:
    def __init__(self, session: AsyncSession, user: WorkbenchUser) -> None:
        user.require_data_scope()
        self.session, self.user = session, user
        self.repository = WorkspaceRepository(session)

    def admin(self) -> None:
        if self.user.role != "admin" or self.user.preview_actor_email:
            raise HTTPException(403, "仅管理员可以配置规划版本")

    async def versions(self, year: int) -> list[PlanningVersionDO]:
        query = select(PlanningVersionDO).where(
            PlanningVersionDO.planning_year == year, PlanningVersionDO.deleted_at.is_(None)
        )
        if self.user.role != "admin":
            query = query.where(PlanningVersionDO.published.is_(True))
        return list(
            (
                await self.session.scalars(
                    query.order_by(PlanningVersionDO.created_at.desc(), PlanningVersionDO.id.desc())
                )
            ).all()
        )

    async def version(self, version_id: str, *, lock: bool = False) -> PlanningVersionDO:
        query = select(PlanningVersionDO).where(
            PlanningVersionDO.id == version_id, PlanningVersionDO.deleted_at.is_(None)
        )
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        version = await self.session.scalar(query)
        if version is None or (not version.published and self.user.role != "admin"):
            raise HTTPException(404, "规划版本不存在或尚未发布")
        return version

    async def resolve(self, year: int, version_id: str | None = None) -> PlanningVersionDO | None:
        if version_id:
            version = await self.version(version_id)
            if version.planning_year != year:
                raise HTTPException(422, "规划版本不属于所选年度")
            return version
        versions = await self.versions(year)
        if versions:
            return next((v for v in versions if v.open), versions[0])
        exists = await self.session.scalar(
            select(PlanningVersionDO.id).where(PlanningVersionDO.planning_year == year).limit(1)
        )
        if exists and self.user.role != "admin":
            raise HTTPException(409, "本年度投资工作台尚未开放，请联系管理员")
        return None

    async def state(self, budget_id: int) -> InitiativeWorkflowDO | None:
        return await self.session.get(InitiativeWorkflowDO, budget_id)

    async def ensure_state(self, budget_id: int) -> InitiativeWorkflowDO:
        state = await self.state(budget_id)
        if state is None:
            state = InitiativeWorkflowDO(
                budget_id=budget_id, requires_resubmission=False, change_reason=""
            )
            self.session.add(state)
            await self.session.flush()
        return state

    async def states_for(
        self, budgets: list[BudgetDO], *, create_missing: bool = False,
    ) -> dict[int, InitiativeWorkflowDO]:
        if not budgets:
            return {}
        states = {state.budget_id: state for state in await self.session.scalars(
            select(InitiativeWorkflowDO).where(
                InitiativeWorkflowDO.budget_id.in_([budget.id for budget in budgets])
            )
        )}
        if create_missing:
            for budget in budgets:
                if budget.id not in states:
                    state = InitiativeWorkflowDO(
                        budget_id=budget.id, requires_resubmission=False, change_reason="",
                    )
                    self.session.add(state)
                    states[budget.id] = state
            await self.session.flush()
        return states

    def permitted(self, budget: BudgetDO) -> bool:
        if self.user.role == "admin":
            return True
        if self.user.role == "management":
            return budget.sector in self.user.sectors
        return (
            budget.department in self.user.departments
            and budget.sector in self.user.sectors
            and (
                self.user.role != "owner"
                or (budget.owner_email or "").lower() == self.user.email.lower()
            )
        )

    async def read_guard(self, budget: BudgetDO) -> PlanningVersionDO | None:
        if budget.deleted_at is not None or not self.permitted(budget):
            raise HTTPException(404, "Initiative 不在当前授权范围")
        if budget.planning_version_id:
            return await self.version(budget.planning_version_id, lock=True)
        return None

    async def writable(
        self, budget: BudgetDO, version: PlanningVersionDO | None = None,
    ) -> PlanningVersionDO | None:
        if not budget.planning_version_id:
            return None
        if self.user.preview_actor_email or not self.permitted(budget):
            raise HTTPException(403, "当前身份不能修改此项目")
        if version is None or version.id != budget.planning_version_id:
            version = await self.version(budget.planning_version_id, lock=True)
        if (
            not version.published
            or not version.open
            or not budget.enabled
        ):
            raise HTTPException(409, "当前未开放编辑或项目已取消，请联系管理员")
        state = await self.state(budget.id)
        if state and state.confirmed_publication_id:
            raise HTTPException(
                409, "方案已提交管理层，须部门撤回提交或管理员驳回全部部门后才能修改"
            )
        return version

    async def workflow(self, budget: BudgetDO, version: PlanningVersionDO | None = None) -> dict:
        state = await self.state(budget.id)
        publication = (
            await self.session.get(WorkspacePublicationDO, state.publication_id)
            if state and state.publication_id
            else None
        )
        if version is None and budget.planning_version_id:
            version = await self.version(budget.planning_version_id)
        saves = await self.repository.latest_draft_save_revisions([budget.id])
        return self._workflow_projection(budget, version, state, publication, saves.get(budget.id))

    async def workflows(
        self, budgets: list[BudgetDO], version: PlanningVersionDO,
        publications: dict[int, list[WorkspacePublicationDO]],
    ) -> dict[int, dict]:
        if not budgets:
            return {}
        states = await self.states_for(budgets)
        saves = await self.repository.latest_draft_save_revisions([budget.id for budget in budgets])
        known_publications = {
            item.id: item for history in publications.values() for item in history
        }
        return {
            budget.id: self._workflow_projection(
                budget, version, states.get(budget.id),
                known_publications.get(states[budget.id].publication_id or 0)
                if budget.id in states and states[budget.id].publication_id is not None else None,
                saves.get(budget.id),
            )
            for budget in budgets
        }

    def _workflow_projection(
        self, budget: BudgetDO, version: PlanningVersionDO | None,
        state: InitiativeWorkflowDO | None, publication: WorkspacePublicationDO | None,
        saved_revision: int | None = None,
    ) -> dict:
        submitted = bool(publication and state and not state.requires_resubmission
                         and publication.published_revision == budget.revision)
        confirmed = bool(
            submitted and state and state.confirmed_publication_id == state.publication_id
        )
        return {
            "submitted": submitted,
            "confirmed": confirmed,
            "hasSavedDraft": saved_revision is not None and (
                not state or state.draft_reset_revision is None
                or saved_revision > state.draft_reset_revision
            ),
            "requiresResubmission": bool(state and state.requires_resubmission),
            "draftResetRevision": state.draft_reset_revision if state else None,
            "ownerEditLocked": bool(state and state.confirmed_publication_id),
            "returnReason": state.return_reason if state else None,
            "publicationId": str(publication.id) if publication else None,
            "submittedRevision": publication.published_revision if publication else None,
            "submittedAt": iso_timestamp(publication.created_at) if publication else None,
            "confirmedAt": iso_timestamp(state.confirmed_at) if state else None,
            "confirmedBy": state.confirmed_by if state else None,
            "editable": bool(
                version
                and version.published
                and version.open
                and budget.enabled
                and not (state and state.confirmed_publication_id)
                and self.user.role in {"owner", "lead"}
                and (budget.owner_email or "").lower() == self.user.email.lower()
                and not self.user.preview_actor_email
            ),
            "changeReason": state.change_reason if state else "",
        }

    async def create(self, payload: PlanningVersionCreateDTO) -> dict:
        self.admin()
        # Existing config row serializes version creation and publish/open operations.
        from app.services.admin_service import AdminService

        await AdminService(self.session, self.user)._locked_config()
        existing = await self.session.get(PlanningVersionDO, payload.id)
        if existing:
            if existing.deleted_at is not None:
                # Preserve the deleted version, its budgets and audit snapshots under
                # a unique internal key before allocating the visible code again.
                archive_id = f"deleted-{uuid4().hex[:22]}"
                await self.session.execute(update(BudgetDO).where(
                    BudgetDO.planning_version_id == payload.id
                ).values(planning_version_id=archive_id))
                await self.session.execute(update(PlanningVersionDO).where(
                    PlanningVersionDO.source_version_id == payload.id
                ).values(source_version_id=archive_id))
                existing.id = archive_id
                await self.session.flush()
                self.repository.add_log(0, "VERSION_ARCHIVE_KEY", self.user.email,
                    {"id": payload.id}, {"id": archive_id}, "保留已删除版本历史并释放编号")
            else:
                raise HTTPException(409, "该版本号已存在，请刷新版本列表或使用其他版本号")
        originals = await self._creation_source_budgets(payload)
        latest = await self.repository.latest_submissions_for([item.id for item in originals])
        from app.core.dealer_identity import dealer_identity
        from app.core.distributor_status import distributor_status
        from app.repositories.reference_repository import ReferenceRepository

        # Resolve identity once across the copied sectors, without historical financial columns.
        has_rows = any(
            item.snapshot.get("initiative", {}).get(key)
            for item in latest.values() for key in ("rows", "selected")
        )
        records = await ReferenceRepository(self.session).list_directory(
            sectors=tuple(sorted({item.sector for item in originals})),
        ) if has_rows else []
        records_by_sector: dict[str, list[Mapping]] = {}
        for record in records:
            records_by_sector.setdefault(str(record["sector"]), []).append(record)
        directory_by_sector = {
            sector: {dealer_identity(row): row for row in sector_records
                     if distributor_status(row["distributor_status"]) == "active"}
            for sector, sector_records in records_by_sector.items()
        }
        from app.services.workspace_service import WorkspaceService

        dealers_by_sector = {
            sector: WorkspaceService._directory_dealers(items)
            for sector, items in records_by_sector.items()
        }
        copies = []
        for original in originals:
            # Copy only the last submitted snapshot, including a returned submission.
            publication = latest.get(original.id)
            snapshot = deepcopy(publication.snapshot.get("initiative", {})) if publication else {}
            sector_records = records_by_sector.get(original.sector, [])
            # Validate legacy collisions before projecting the detached copy.
            await self._normalize_legacy_copy_rows(
                original, [dict(r) for r in snapshot.get("rows", [])], sector_records,
            )
            snapshot = WorkspaceService._active_roster(
                {**snapshot, "sector": original.sector}, dealers_by_sector.get(original.sector, []),
            )
            copies.append((original, snapshot))
        version = PlanningVersionDO(
            id=payload.id,
            name=payload.name,
            planning_year=payload.planning_year,
            source_version_id=payload.source_version_id,
            published=False,
            open=False,
            revision=0,
            created_by=self.user.email,
        )
        self.session.add(version)
        await self.session.flush()
        new_budgets = []
        for original, snapshot in copies:
            rows, other = snapshot.get("rows", []), snapshot.get("otherBudgets", [])
            budget = BudgetDO(
                planning_year=original.planning_year,
                planning_version_id=version.id,
                initiative_key=original.initiative_key or str(original.id),
                enabled=original.enabled,
                sector=original.sector,
                department=original.department,
                resource_type=original.resource_type,
                initiative_name=original.initiative_name,
                owner_email=original.owner_email,
                plan_budget_amount=original.plan_budget_amount,
                allocate_budget_amount=sum(
                    (Decimal(str(r["amount"])) for r in rows + other), Decimal(0)
                ),
                revision=0,
                status=0,
                input_source="VERSION_COPY",
            )
            self.session.add(budget)
            new_budgets.append((budget, snapshot))
        # Allocate parent IDs in one flush, then insert child tables without per-row RETURNING.
        await self.session.flush()
        allocations, reserves = [], []
        for budget, snapshot in new_budgets:
            rows, other = snapshot.get("rows", []), snapshot.get("otherBudgets", [])
            allocations.extend(self.repository.allocation_values(
                budget, rows, directory_by_sector.get(budget.sector, {}),
            ))
            reserves.extend(self.repository.other_values(budget.id, other))
        await self.repository.insert_allocations(allocations)
        await self.repository.insert_other(reserves)
        if new_budgets:
            await self.session.execute(
                insert(cast(Table, InitiativeWorkflowDO.__table__)),
                [{"budget_id": budget.id, "requires_resubmission": False, "change_reason": ""}
                 for budget, _ in new_budgets],
            )
        self.repository.add_log(
            0,
            "VERSION_CREATE",
            self.user.email,
            None,
            version_view(version),
            "创建空白版本，待配置 Initiative" if payload.creation_mode == "empty"
            else "从最后已提交快照建立独立草稿；提交和确认状态不继承",
        )
        await self.session.commit()
        return version_view(version)

    async def _creation_source_budgets(self, payload: PlanningVersionCreateDTO) -> list[BudgetDO]:
        if payload.creation_mode == "empty":
            return []
        # Legacy clients omit the mode when initializing the year's first version.
        source = None
        if payload.source_version_id:
            source = await self.version(payload.source_version_id, lock=True)
            if source.planning_year != payload.planning_year:
                raise HTTPException(422, "复制来源必须属于同一规划年度")
            if not source.published or payload.id <= source.id:
                raise HTTPException(422, "新版本须晚于所选已发布来源版本")
        elif await self.session.scalar(
            select(PlanningVersionDO.id)
            .where(
                PlanningVersionDO.planning_year == payload.planning_year,
                PlanningVersionDO.deleted_at.is_(None),
            )
            .limit(1)
        ):
            raise HTTPException(422, "已有规划版本，请明确选择复制来源")
        query = (
            select(BudgetDO)
            .where(
                BudgetDO.planning_year == payload.planning_year,
                BudgetDO.planning_version_id == (source.id if source else None),
                BudgetDO.deleted_at.is_(None),
            )
            .order_by(BudgetDO.id)
        )
        return list((await self.session.scalars(query.with_for_update())).all())

    async def _normalize_legacy_copy_rows(
        self, budget: BudgetDO, rows: list[dict], records: Sequence[Mapping] | None = None,
    ) -> None:
        """Resolve plain legacy codes only in the detached copy, never in source snapshots."""
        from app.core.dealer_identity import dealer_identity
        from app.repositories.reference_repository import ReferenceRepository

        legacy_rows = [row for row in rows if not row["dealerId"].startswith("history:")]
        if not legacy_rows:
            return
        if records is None:
            records = await ReferenceRepository(self.session).list_directory((budget.sector,))
        identities: dict[str, set[str]] = {}
        for record in records:
            identities.setdefault(str(record["distributor_code"]), set()).add(
                dealer_identity(record)
            )
        for row in legacy_rows:
            candidates = identities.get(row["dealerId"], set())
            if len(candidates) > 1:
                raise HTTPException(
                    422,
                    f"项目“{budget.initiative_name}”的旧经销商编码“{row['dealerId']}”"
                    f"在 {budget.sector} 对应多个 SD/RSM，请先在来源方案中重新选择并提交，"
                    "再创建版本",
                )
            if len(candidates) == 1:
                row["dealerId"] = next(iter(candidates))
        if len({row["dealerId"] for row in rows}) != len(rows):
            raise HTTPException(
                422,
                f"项目“{budget.initiative_name}”的旧编码与组织身份指向同一经销商，"
                "请先在来源方案中重新选择名单并提交，再创建版本",
            )

    async def update(self, version_id: str, payload: PlanningVersionUpdateDTO) -> dict:
        self.admin()
        from app.services.admin_service import AdminService

        await AdminService(self.session, self.user)._locked_config()
        version = await self.version(version_id, lock=True)
        self.check_revision(version, payload.expected_revision)
        if version.published and payload.published is False:
            raise HTTPException(
                409, "已启用版本不能撤回可见性；停止分配请使用停用，隐藏版本请使用移除",
            )
        before = version_view(version)
        if "name" in payload.model_fields_set:
            if payload.name is None:
                raise HTTPException(422, "版本名称不能为空")
            version.name = payload.name
        if "id" in payload.model_fields_set:
            if payload.id is None:
                raise HTTPException(422, "版本编码不能为空")
            if payload.id != version_id:
                if await self.session.get(PlanningVersionDO, payload.id):
                    raise HTTPException(409, "版本编码已存在或已被历史版本使用")
                await self.session.execute(update(BudgetDO).where(
                    BudgetDO.planning_version_id == version_id
                ).values(planning_version_id=payload.id))
                await self.session.execute(update(PlanningVersionDO).where(
                    PlanningVersionDO.source_version_id == version_id
                ).values(source_version_id=payload.id, revision=PlanningVersionDO.revision + 1))
                version.id = payload.id
        if payload.published is True or payload.open is True:
            budgets = await self.session.scalars(
                select(BudgetDO).where(
                    BudgetDO.planning_version_id == version.id, BudgetDO.enabled.is_(True)
                )
            )
            if any(
                budget.plan_budget_amount < 0
                or budget.plan_budget_amount != budget.plan_budget_amount.to_integral_value()
                for budget in budgets
            ):
                raise HTTPException(
                    422, "当前版本包含非整数预算，请在本版项目配置修正为非负整数元后再发布或开放"
                )
        for name in ("published", "open"):
            if name in payload.model_fields_set:
                if getattr(payload, name) is None:
                    raise HTTPException(422, "发布与开放状态不能为 null")
                setattr(version, name, getattr(payload, name))
        activating = version.published and version.open and (
            payload.open is True or payload.published is True
        )
        if version.open and not version.published:
            raise HTTPException(422, "仅已发布的版本可以开放")
        if activating:
            await self.close_other_versions(version)
        version.revision += 1
        self.repository.add_log(0, "VERSION_UPDATE", self.user.email, before, version_view(version))
        await self.session.commit()
        return version_view(version)

    async def close_other_versions(self, version: PlanningVersionDO) -> None:
        others = list((await self.session.scalars(
            select(PlanningVersionDO).where(
                PlanningVersionDO.id != version.id,
                PlanningVersionDO.deleted_at.is_(None), PlanningVersionDO.open.is_(True),
            ).order_by(PlanningVersionDO.id).with_for_update()
            .execution_options(populate_existing=True)
        )).all())
        # The caller holds the global configuration lock before locking versions.
        # Switching the submission window never changes allocations or confirmations.
        for other in others:
            before = version_view(other)
            other.open = False
            other.revision += 1
            self.repository.add_log(
                0, "VERSION_DEACTIVATE", self.user.email, before, version_view(other),
                f"开放版本 {version.id}，自动停用其他版本",
            )

    async def release(self, version_id: str, payload: PlanningVersionReleaseDTO) -> dict:
        self.admin()
        from app.services.admin_service import AdminService

        await AdminService(self.session, self.user)._locked_config()
        version = await self.version(version_id, lock=True)
        self.check_revision(version, payload.expected_revision)
        if not version.published:
            raise HTTPException(409, "仅已发布版本可以驳回全部部门")
        before = version_view(version)
        budgets = list((await self.session.scalars(
            select(BudgetDO).where(BudgetDO.planning_version_id == version_id,
                                   BudgetDO.deleted_at.is_(None))
        )).all())
        states = (await self.states_for(budgets, create_missing=True)).values()
        for state in states:
            state.owner_edit_locked = False
            state.confirmed_publication_id = None
            state.confirmed_by = None
            state.confirmed_at = None
            # Keep submissions, dirty drafts and existing resubmission requirements intact.
        version.open = True
        await self.close_other_versions(version)
        version.revision += 1
        self.repository.add_log(0, "VERSION_RELEASE", self.user.email, before,
                                version_view(version), payload.reason)
        await self.session.commit()
        return {"version": version_view(version), "releasedInitiatives": len(budgets)}

    async def clear_drafts(self, version_id: str, payload: PlanningVersionClearDraftsDTO) -> dict:
        self.admin()
        if not payload.confirmed:
            raise HTTPException(422, "请再次确认清空此版本全部草稿")
        version = await self.version(version_id, lock=True)
        self.check_revision(version, payload.expected_revision)
        budgets = list(await self.session.scalars(
            select(BudgetDO).where(BudgetDO.planning_version_id == version.id,
                                   BudgetDO.deleted_at.is_(None))
            .order_by(BudgetDO.id).with_for_update().execution_options(populate_existing=True)
        ))
        before = version_view(version)
        states = await self.states_for(budgets, create_missing=True)
        await self.repository.clear_draft_rows([b.id for b in budgets])
        for budget in budgets:
            budget.allocate_budget_amount = Decimal(0)
            budget.editor_state = None
            budget.status = 0
            # Advance even empty drafts so a tab opened before the reset cannot save over it.
            budget.revision += 1
            state = states[budget.id]
            state.draft_reset_revision = budget.revision
            state.publication_id = None
            state.confirmed_publication_id = None
            state.confirmed_by = None
            state.confirmed_at = None
            state.owner_edit_locked = False
            state.requires_resubmission = False
            state.change_reason = ""
            state.return_reason = None
        version.revision += 1
        result = {"version": version_view(version), "clearedInitiatives": len(budgets)}
        self.repository.add_log(
            0, "VERSION_CLEAR_DRAFTS", self.user.email, before, result,
            f"规划版本 {version.id} 已清空 {len(budgets)} 个 Initiative 的拆分草稿",
        )
        await self.session.commit()
        return result

    async def deletion_info(self, version_id: str) -> dict:
        self.admin()
        version = await self.version(version_id)
        count = await self.session.scalar(
            select(func.count(WorkspacePublicationDO.id)).where(
                WorkspacePublicationDO.budget_id.in_(
                    select(BudgetDO.id).where(BudgetDO.planning_version_id == version_id)
                )
            )
        )
        return {"revision": version.revision, "submittedCount": count or 0,
                "canDelete": not version.open or not version.published}

    async def delete(self, version_id: str, payload: PlanningVersionDeleteDTO) -> dict:
        self.admin()
        from app.services.admin_service import AdminService

        await AdminService(self.session, self.user)._locked_config()
        version = await self.version(version_id, lock=True)
        self.check_revision(version, payload.expected_revision)
        if version.published and version.open:
            raise HTTPException(409, "请先停用，再移除规划版本")
        info = await self.deletion_info(version_id)
        if info["submittedCount"] and not payload.confirm_submitted:
            raise HTTPException(409, "该版本存在已提交内容，请勾选确认后再次确认移除")
        before = version_view(version)
        version.open = False
        version.published = False
        version.deleted_at = utc_now()
        version.revision += 1
        self.repository.add_log(0, "VERSION_DELETE", self.user.email, before,
                                {"submittedCount": info["submittedCount"]},
                                "删除版本，历史数据保留供审计")
        await self.session.commit()
        return {"id": version_id, "deleted": True}

    @staticmethod
    def check_revision(version: PlanningVersionDO, expected: int) -> None:
        if version.revision != expected:
            raise HTTPException(409, "版本内容或提交状态已变化，请刷新后重试")

    def department_authorized(self, sector: str, department: str, *, mutate: bool) -> None:
        if self.user.role == "admin":
            return
        if (
            self.user.role != "lead"
            or sector not in self.user.sectors
            or department not in self.user.departments
            or (mutate and self.user.preview_actor_email)
        ):
            raise HTTPException(403, "无权操作当前部门方案")

    async def department_budgets(
        self, version_id: str, sector: str, department: str
    ) -> list[BudgetDO]:
        return list(
            (
                await self.session.scalars(
                    select(BudgetDO)
                    .where(
                        BudgetDO.planning_version_id == version_id,
                        BudgetDO.sector == sector,
                        BudgetDO.department == department,
                        BudgetDO.enabled.is_(True),
                    )
                    .order_by(BudgetDO.id)
                )
            ).all()
        )

    async def department(self, version_id: str, sector: str, department: str) -> dict:
        self.department_authorized(sector, department, mutate=False)
        version = await self.version(version_id, lock=True)
        budgets = await self.department_budgets(version_id, sector, department)
        from app.services.workspace_service import WorkspaceService

        workspace = WorkspaceService(self.session, self.user)
        states = await self.states_for(budgets)
        publications = await self.repository.publications_by_ids([
            state.publication_id for state in states.values() if state.publication_id is not None
        ])
        items = []
        for budget in budgets:
            state = states.get(budget.id)
            publication = publications.get(state.publication_id or 0) if state else None
            item = WorkspaceService._budget_projection(budget, [], [])
            if publication:
                item.update(workspace._publication(publication)["initiative"])
                item["department"] = budget.department
            item["workflow"] = self._workflow_projection(budget, version, state, publication)
            item["ownerLabel"] = budget.owner_email
            item["allocationVisible"] = bool(publication)
            items.append(item)
        submitted = sum(i["workflow"]["submitted"] for i in items)
        confirmed = sum(i["workflow"]["confirmed"] for i in items)
        return {
            "version": version_view(version),
            "sector": sector,
            "department": department,
            "items": items,
            "total": len(items),
            "submitted": submitted,
            "confirmed": confirmed,
            "canConfirm": bool(
                items and submitted == len(items) and confirmed < len(items)
                and version.published and version.open
                and self.user.role == "lead" and not self.user.preview_actor_email
            ),
            "canWithdraw": bool(confirmed and version.published and version.open
                                and self.user.role == "lead"
                                and not self.user.preview_actor_email),
        }

    async def department_action(
        self, version_id: str, action: str, payload: DepartmentActionDTO
    ) -> dict:
        self.department_authorized(payload.sector, payload.department, mutate=True)
        if self.user.role != "lead":
            raise HTTPException(403, "部门提交和撤回仅限部门负责人；管理员请使用驳回全部部门")
        if action not in {"confirm", "withdraw"}:
            raise HTTPException(422, "已取消退回 Owner 流程，请撤回部门提交")
        version = await self.version(version_id, lock=True)
        self.check_revision(version, payload.expected_revision)
        if not version.published or not version.open:
            raise HTTPException(409, "当前未开放提交，不能提交或撤回部门方案")
        budgets = await self.department_budgets(version_id, payload.sector, payload.department)
        by_budget = await self.states_for(budgets, create_missing=True)
        states = [(b, by_budget[b.id]) for b in budgets]
        if not states:
            raise HTTPException(422, "当前部门没有启用项目")
        if payload.initiative_id or payload.owner_email:
            raise HTTPException(422, "部门确认和撤回必须针对整个部门")
        if action == "confirm":
            publications = await self.repository.publications_by_ids([
                state.publication_id for _, state in states if state.publication_id is not None
            ])
            if not version.published or any([
                not self._workflow_projection(
                    b, version, state, publications.get(state.publication_id or 0),
                )["submitted"] for b, state in states
            ]):
                raise HTTPException(409, "所有启用项目提交齐全后才能统一确认")
            for _, state in states:
                state.owner_edit_locked = True
                state.confirmed_publication_id = state.publication_id
                state.confirmed_by = self.user.email
                state.confirmed_at = utc_now()
        elif action == "withdraw":
            if not payload.reason:
                raise HTTPException(422, "请填写撤回原因")
            if not any(s.confirmed_publication_id for _, s in states):
                raise HTTPException(409, "当前部门尚未确认")
            for _, state in states:
                state.owner_edit_locked = False
                state.confirmed_publication_id = None
                state.confirmed_by = None
                state.confirmed_at = None
        for budget, state in states:
            self.repository.add_log(
                budget.id,
                "DEPARTMENT_" + action.upper(),
                self.user.email,
                None,
                {"versionId": version.id, "publicationId": state.publication_id},
                payload.reason,
            )
        version.revision += 1
        await self.session.commit()
        return await self.department(version_id, payload.sector, payload.department)

    async def edit_initiative(
        self, version_id: str, budget_id: int | None, payload: VersionInitiativeDTO,
        *, commit: bool = True, catalog: OrganizationCatalog | None = None,
    ) -> dict:
        self.admin()
        from app.services.admin_service import AdminService

        admin = AdminService(self.session, self.user)
        if catalog is None:
            catalog = await admin.locked_catalog()
        version = await self.version(version_id, lock=True)
        self.check_revision(version, payload.expected_revision)
        owner = await admin._owner(payload.ownerId, payload.department)
        if payload.sector not in (owner.sector or []):
            raise HTTPException(422, "Owner 未获授权当前业务线")
        budget = await self.session.get(BudgetDO, budget_id) if budget_id else None
        if budget_id and (budget is None or budget.planning_version_id != version_id
                          or budget.deleted_at is not None):
            raise HTTPException(404, "项目不存在于当前版本")
        resource_type = admin.budget_resource_key(catalog, payload, budget)
        if budget and (
            budget.initiative_name == payload.name
            and budget.resource_type == resource_type
            and budget.sector == payload.sector
            and budget.department == payload.department
            and (budget.owner_email or "").lower() == owner.email.lower()
            and budget.plan_budget_amount == payload.budget
            and budget.enabled == payload.enabled
        ):
            return {"id": str(budget.id), "version": version_view(version)}
        if budget and budget.sector != payload.sector and await self.repository.rows_for(budget.id):
            raise HTTPException(
                422,
                "项目已有经销商名单（包括零金额行），不能切换业务线。"
                "请先撤回部门提交或由管理员驳回全部部门，由 Owner 清空名单并保存后再修改业务线",
            )
        duplicate = await self.session.scalar(
            select(BudgetDO.id).where(
                BudgetDO.planning_version_id == version_id,
                BudgetDO.sector == payload.sector,
                BudgetDO.department == payload.department,
                BudgetDO.initiative_name == payload.name,
                BudgetDO.resource_type == resource_type,
                BudgetDO.id != (budget_id or 0),
                BudgetDO.deleted_at.is_(None),
            )
        )
        if duplicate:
            raise HTTPException(409, "当前版本已存在同名项目")
        previous_scope = (budget.sector, budget.department) if budget else None
        if budget is None:
            budget = BudgetDO(
                planning_version_id=version_id,
                initiative_key=uuid4().hex,
                planning_year=version.planning_year,
                revision=0,
                allocate_budget_amount=0,
                status=0,
                input_source="VERSION_ADMIN",
            )
            self.session.add(budget)
        budget.initiative_name, budget.resource_type = payload.name, resource_type
        budget.sector, budget.department, budget.owner_email = (
            payload.sector,
            payload.department,
            owner.email,
        )
        budget.plan_budget_amount, budget.enabled = payload.budget, payload.enabled
        budget.revision = (budget.revision or 0) + 1
        budget.status = 0
        await self.session.flush()
        from app.repositories.admin_repository import AdminRepository

        await AdminRepository(self.session).sync_allocation_metadata(budget)
        await self.invalidate_project_confirmations(version, budget, payload.reason, previous_scope)
        self.repository.add_log(
            budget.id,
            "VERSION_INITIATIVE_EDIT",
            self.user.email,
            None,
            {"versionId": version_id, "enabled": budget.enabled},
            payload.reason,
        )
        if commit:
            await self.session.commit()
        return {"id": str(budget.id), "version": version_view(version)}


    async def invalidate_project_confirmations(
        self, version: PlanningVersionDO, budget: BudgetDO, reason: str,
        previous_scope: tuple[str, str] | None = None,
    ) -> None:
        state = await self.ensure_state(budget.id)
        if state.publication_id:
            state.requires_resubmission = True
            state.return_reason = reason
        affected_scopes = {(budget.sector, budget.department)}
        if previous_scope is not None:
            affected_scopes.add(previous_scope)
        for sector, department in affected_scopes:
            department_budgets = await self.department_budgets(version.id, sector, department)
            department_states = await self.states_for(department_budgets, create_missing=True)
            for other_state in department_states.values():
                other_state.owner_edit_locked = False
                other_state.confirmed_publication_id = None
                other_state.confirmed_by = None
                other_state.confirmed_at = None
        # Also clear confirmation on a now-disabled project.
        state.owner_edit_locked = False
        state.confirmed_publication_id = None
        state.confirmed_by = None
        state.confirmed_at = None
        # Project configuration changes invalidate only the affected workflow scopes.
        # Publishing/stopping a version remains an explicit administrator operation.
        version.revision += 1

    async def remove_project(
        self, version: PlanningVersionDO, budget: BudgetDO, reason: str,
    ) -> None:
        budget.deleted_at = utc_now()
        budget.enabled = False
        budget.revision += 1
        await self.session.flush()
        await self.invalidate_project_confirmations(version, budget, "")
        self.repository.add_log(
            budget.id, "VERSION_INITIATIVE_REMOVE", self.user.email,
            {"versionId": version.id, "name": budget.initiative_name}, None, reason,
        )

    async def remove_projects(
        self, versions: dict[str, PlanningVersionDO], budgets: list[BudgetDO], reason: str,
    ) -> None:
        if not budgets:
            return
        scopes = {(b.planning_version_id, b.sector, b.department) for b in budgets}
        for budget in budgets:
            budget.deleted_at = utc_now()
            budget.enabled = False
            budget.revision += 1
        await self.session.flush()
        predicates = [and_(BudgetDO.planning_version_id == version_id,
                           BudgetDO.sector == sector, BudgetDO.department == department)
                      for version_id, sector, department in scopes]
        remaining = list(await self.session.scalars(
            select(BudgetDO).where(BudgetDO.enabled.is_(True), or_(*predicates))
        ))
        states = await self.states_for(budgets + remaining, create_missing=True)
        for state in states.values():
            state.owner_edit_locked = False
            state.confirmed_publication_id = None
            state.confirmed_by = None
            state.confirmed_at = None
        for budget in budgets:
            state = states[budget.id]
            if state.publication_id:
                state.requires_resubmission = True
                state.return_reason = ""
            assert budget.planning_version_id is not None
            version = versions[budget.planning_version_id]
            version.revision += 1
            self.repository.add_log(
                budget.id, "VERSION_INITIATIVE_REMOVE", self.user.email,
                {"versionId": version.id, "name": budget.initiative_name}, None, reason,
            )

    async def import_initiatives(
        self, version_id: str, payload: VersionInitiativesImportDTO,
    ) -> dict:
        self.admin()
        if self.user.preview_actor_email:
            raise HTTPException(403, "模拟用户视角仅供查看")
        from app.services.admin_service import AdminService

        try:
            catalog = await AdminService(self.session, self.user).locked_catalog()
            version = await self.version(version_id, lock=True)
            self.check_revision(version, payload.expected_revision)
            original_version = version_view(version)
            if (len(set(payload.deleted_ids)) != len(payload.deleted_ids)
                    or set(payload.deleted_ids) & {item.id for item in payload.items}):
                raise HTTPException(422, "移除项目不能重复或同时更新")
            if not payload.items and not payload.deleted_ids:
                raise HTTPException(422, "没有需要导入的变更")
            for budget_id in payload.deleted_ids:
                budget = await self.session.get(BudgetDO, budget_id)
                if budget is None or budget.planning_version_id != version_id or budget.deleted_at:
                    raise HTTPException(404, "待移除项目不存在于当前版本")
                await self.remove_project(version, budget, "管理员确认移除项目")
            results = []
            for index, item in enumerate(payload.items, 2):
                command = VersionInitiativeDTO(**{
                    **item.model_dump(exclude={"id", "expected_revision"}),
                    "expected_revision": version.revision,
                })
                try:
                    results.append(await self.edit_initiative(
                        version_id, item.id, command, commit=False, catalog=catalog,
                    ))
                except HTTPException as exc:
                    raise HTTPException(exc.status_code, f"第 {index} 行：{exc.detail}") from exc
            result = {"total": len(results), "items": results,
                      "deleted": len(payload.deleted_ids),
                      "version": original_version if payload.preview else version_view(version)}
            if payload.preview:
                await self.session.rollback()
            else:
                await self.session.commit()
            return result
        except Exception:
            await self.session.rollback()
            raise
