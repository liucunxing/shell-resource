from collections import Counter
from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import Protocol

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dealer_identity import dealer_identity
from app.core.departments import departments
from app.core.distributor_status import distributor_status
from app.core.history_policy import configured_investment_exchange_rate, configured_ytd_cutoff
from app.core.resource_access import (
    configured_history_resources_by_department,
    default_department_resources,
    historical_resource_access,
)
from app.core.timestamps import iso_timestamp
from app.dependencies.workbench_user import WorkbenchUser
from app.models.do.budget import BudgetDO
from app.models.do.budget_distributor import BudgetDistributorDO
from app.models.do.planning import PlanningVersionDO
from app.models.do.workspace import (
    BudgetChangeLogDO,
    UserPermissionDO,
    WorkspacePublicationDO,
    default_budget_reasons,
)
from app.repositories.reference_repository import ReferenceRepository
from app.repositories.workspace_repository import WorkspaceRepository
from app.schemas.dto.workbench import InitiativeDraftUpdateDTO, PublishDTO
from app.services.distributor_directory_service import DistributorDirectoryService
from app.services.history_snapshot import history_snapshot
from app.services.planning_service import PlanningService, version_view
from app.services.reference_service import ReferenceService


class DistributorDirectory(Protocol):
    async def distributor_codes(self, sectors: tuple[str, ...]) -> set[str]: ...


class WorkspaceService:
    """V1.4 draft and publication operations. Values are Decimal until projection."""

    def __init__(
        self,
        session: AsyncSession,
        user: WorkbenchUser,
        directory_service: DistributorDirectory | None = None,
    ) -> None:
        user.require_data_scope()
        self.session = session
        self.user = user
        self.repository = WorkspaceRepository(session)
        self.directory_service = directory_service or DistributorDirectoryService(session)

    async def get_workspace(
        self, planning_year: int, *, synced_only: bool = False, version_id: str | None = None,
        comparison_summary: bool = False,
    ) -> dict:
        department, sector, owner = self._scope()
        planning = PlanningService(self.session, self.user)
        version = await planning.resolve(planning_year, version_id)
        own_drafts = []
        if version:
            # Hold the same version lock as workflow mutations while projecting a coherent read.
            version = await planning.version(version.id, lock=True)
            budgets = await self.repository.list_budgets(
                planning_year, department, sector, owner, version.id
            )
            budgets = [budget for budget in budgets if planning.permitted(budget)
                       and (budget.enabled or self.user.role == "admin")]
            rows_by_budget, other_by_budget, history_by_budget = (
                await self.repository.projection_rows(
                    [budget.id for budget in budgets],
                    include_drafts=self.user.role not in {"lead", "management"} and not synced_only
                    and not comparison_summary,
                )
            )
            workflows = await planning.workflows(budgets, version, history_by_budget)
            if self.user.role == "lead" and not synced_only and not comparison_summary:
                owned = [
                    b for b in budgets if (b.owner_email or "").lower() == self.user.email.lower()
                ]
                own_rows, own_other, _ = await self.repository.projection_rows(
                    [b.id for b in owned]
                )
                for budget in owned:
                    history = history_by_budget.get(budget.id, [])
                    item = self._budget_projection(
                        budget, own_rows.get(budget.id, []), own_other.get(budget.id, []),
                        history[-1] if history else None,
                    )
                    workflow = workflows[budget.id].copy()
                    item.update(
                        planningVersionId=version.id, initiativeKey=budget.initiative_key,
                        enabled=budget.enabled, workflow=workflow, editable=workflow["editable"],
                        allocationVisible=True, changeReason=workflow["changeReason"],
                    )
                    own_drafts.append(item)
            initiatives, publications = [], []
            summaries = []
            for budget in budgets:
                workflow = workflows[budget.id]
                history = history_by_budget.get(budget.id, [])
                history = [p for p in history if self._publication_in_scope(p)]
                publication = history[-1] if history else None
                visible = (
                    self.user.role in {"owner", "admin"}
                    or (self.user.role == "lead" and workflow["submitted"])
                    or workflow["confirmed"]
                )
                if comparison_summary:
                    visible_publication = publication if visible else None
                    item = (
                        visible_publication.snapshot.get("initiative", {}) if visible_publication
                        else self._budget_projection(budget, [], [])
                    )
                    summaries.append((budget, visible_publication, workflow["confirmed"]))
                    initiatives.append(item)
                    continue
                # Upper levels receive only submitted / confirmed immutable snapshots.
                if self.user.role in {"lead", "management"} or synced_only:
                    item = (
                        self._publication(publication)["initiative"]
                        if visible and publication
                        else self._budget_projection(budget, [], [])
                    )
                else:
                    item = self._budget_projection(
                        budget,
                        rows_by_budget.get(budget.id, []),
                        other_by_budget.get(budget.id, []),
                        publication,
                    )
                item.update(
                    planningVersionId=version.id,
                    initiativeKey=budget.initiative_key,
                    enabled=budget.enabled,
                    workflow=workflow,
                    editable=workflow["editable"],
                    allocationVisible=visible,
                    changeReason=workflow["changeReason"],
                )
                if not visible:
                    workflow["changeReason"] = ""
                    item["changeReason"] = ""
                    item.update(
                        rows=[],
                        otherBudgets=[],
                        reserve=None,
                        nonDealer=None,
                        publishedAt=None,
                        publishedRevision=None,
                    )
                initiatives.append(item)
                if self.user.role in {"owner", "admin"}:
                    publications.extend(history)
                elif visible and publication:
                    publications.append(publication)
            if comparison_summary:
                projected = await self._project_legacy_items(initiatives)
                return {"initiatives": [
                    self._comparison_summary(b, pub, confirmed, item)
                    for (b, pub, confirmed), item in zip(summaries, projected, strict=True)
                ]}
        elif self.user.role == "management" or synced_only:
            publications = await self.repository.latest_publications(
                planning_year, department, sector, owner
            )
            publications = [p for p in publications if self._publication_in_scope(p)]
            initiatives = [self._publication(item)["initiative"] for item in publications]
        else:
            budgets = await self.repository.list_budgets(planning_year, department, sector, owner)
            rows_by_budget, other_by_budget, history_by_budget = (
                await self.repository.projection_rows([budget.id for budget in budgets])
            )
            initiatives = []
            publications = []
            for budget in budgets:
                rows = rows_by_budget.get(budget.id, [])
                other = other_by_budget.get(budget.id, [])
                history = history_by_budget.get(budget.id, [])
                initiatives.append(
                    self._budget_projection(budget, rows, other, history[-1] if history else None)
                )
                publications.extend(history)
        budget_ids = [int(item["id"]) for item in initiatives if str(item.get("id", "")).isdigit()]
        config = await self.repository.config()
        users = await self.repository.list_users() if self.user.role == "admin" else []
        reference_service = ReferenceService(self.session)
        dealers = await reference_service.get_dealers(
            planning_year,
            self.user.departments if self.user.role in {"owner", "lead"} else None,
            sectors=self.user.dealer_sectors,
            user=self.user, include_inactive=True,
        )
        # Old allocations/publications stored plain distributor codes. Resolve
        # detached API copies against this sector's current history identities;
        # the persisted allocations and immutable snapshots remain unchanged.
        aliases = (config.reference or {}).get("departmentAliases", {}) if config else {}
        initiatives = [self._active_roster(self._project_department(item, aliases), dealers)
                       for item in initiatives]
        own_drafts = [self._active_roster(item, dealers) for item in own_drafts]
        if self.user.role != "owner":
            for item in initiatives:
                # A review fingerprint can contain draft reserve amounts and notes.
                item["editorState"] = None
        publication_map = self._publication_map(publications)
        for versions in publication_map.values():
            for publication in versions:
                publication["department"] = aliases.get(
                    publication["department"], publication["department"]
                )
                publication["initiative"] = self._active_roster(
                    self._project_department(publication["initiative"], aliases), dealers,
                )
        dealers = [dealer for dealer in dealers if dealer["status"] == "active"]
        ytd_cutoff_month = configured_ytd_cutoff(config.reference if config else None)
        exchange_rate = configured_investment_exchange_rate(config.reference if config else None)
        snapshot = history_snapshot(
            planning_year, dealers, ytd_cutoff_month=ytd_cutoff_month,
            investment_exchange_rate=exchange_rate,
            coverage=reference_service.coverage,
            coverage_confirmation_status=reference_service.coverage_confirmation_status,
            target_coverage=reference_service.target_coverage,
            target_confirmation_status=reference_service.target_confirmation_status,
        )
        audit = []
        if self.user.role != "management":
            audit = [
                self._audit(item)
                for item in await self.repository.logs_for(
                    budget_ids, admin=self.user.role == "admin"
                )
            ]
        catalog = await self.repository.organization_catalog(config)
        state = {
            "organizationCatalog": catalog.model_dump(),
            "schemaVersion": 3 if version else 2,
            "legendColors": (
                (config.reference or {}).get("displaySettings", {}).get("legendColors", {})
                if config else {}
            ),
            "planningVersion": version_view(version) if version else None,
            "currentVersionId": version.id if version else None,
            "planningVersions": [version_view(v) for v in await planning.versions(planning_year)],
            "roleResources": config.role_resources if config else {},
            "healthThresholds": config.health_thresholds if config else {},
            "ytdCutoffMonth": snapshot["manifest"]["effectiveYtdCutoffMonth"],
            "configuredYtdCutoffMonth": ytd_cutoff_month,
            "historyInvestmentExchangeRate": exchange_rate,
            "departmentResources": config.department_resources
            if config
            else default_department_resources(),
            "dataBasis": "synced" if self.user.role == "management" or synced_only else "draft",
            "scenario": "api",
            "initiatives": initiatives,
            "ownInitiatives": own_drafts,
            "departments": {
                entry.key: {
                    "status": "collecting",
                    "versions": [],
                    "activeVersionId": None,
                    "comments": [],
                }
                for entry in catalog.departments
            },
            "reference": snapshot["manifest"],
            "guide": config.guide if config else {"version": 0, "text": ""},
            "budgetReasons": config.budget_reasons if config else default_budget_reasons(),
            "budgetReasonVersion": config.budget_reason_version if config else 0,
            "publications": publication_map,
            "audit": audit,
            "final": None,
            "configRevision": config.revision if config else 0,
        }
        if self.user.role == "admin":
            state["historyResourcesByDepartment"] = configured_history_resources_by_department(
                config.reference if config else None,
            )
        return {
            "identity": await self._profile_identity(),
            "state": state,
            "data": {
                "metadata": {"planningYear": planning_year},
                "historySnapshot": snapshot,
                "initiatives": initiatives,
                "allocations": [],
                "dealers": dealers,
            },
            "users": [self._user(item) for item in users],
        }

    def _comparison_summary(
        self, budget: BudgetDO, publication: WorkspacePublicationDO | None,
        confirmed: bool, item: dict,
    ) -> dict:
        summary = {k: item.get(k) for k in (
            "name", "ownerId", "ownerName", "department", "resourceType", "sector", "budget",
        )}
        summary.update(
            id=str(item.get("id") or budget.id),
            initiativeKey=item.get("initiativeKey") or budget.initiative_key,
            enabled=item.get("enabled", budget.enabled),
            allocationVisible=bool(publication),
            workflow={"confirmed": confirmed},
            allocationTotal=sum(float(row.get("amount") or 0) for row in (item.get("rows") or [])),
            reserveTotal=sum(
                float(row.get("amount") or 0) for row in (item.get("otherBudgets") or [])
            ),
        )
        return summary

    async def _reference_metadata(self, planning_year: int) -> dict:
        reference_service = ReferenceService(self.session)
        dealers = await reference_service.get_dealers(
            planning_year,
            self.user.departments if self.user.role in {"owner", "lead"} else None,
            sectors=self.user.dealer_sectors,
            user=self.user,
        )
        config = await self.repository.config()
        return dict(history_snapshot(
            planning_year, dealers,
            ytd_cutoff_month=configured_ytd_cutoff(config.reference if config else None),
            investment_exchange_rate=configured_investment_exchange_rate(
                config.reference if config else None,
            ),
            coverage=reference_service.coverage,
            coverage_confirmation_status=reference_service.coverage_confirmation_status,
            target_coverage=reference_service.target_coverage,
            target_confirmation_status=reference_service.target_confirmation_status,
        )["manifest"])

    async def get_draft(self, budget_id: int) -> dict:
        budget = await self._scoped_budget(budget_id, writable=False)
        latest = (await self.repository.latest_submissions_for([budget_id])).get(budget_id)
        item = self._budget_projection(
            budget,
            await self.repository.rows_for(budget.id),
            await self.repository.other_for(budget.id),
            latest,
        )
        if budget.planning_version_id:
            planning = PlanningService(self.session, self.user)
            workflow = await planning.workflow(budget)
            if (
                self.user.role == "lead"
                and (budget.owner_email or "").lower() != self.user.email.lower()
            ):
                item = (
                    self._publication(latest)["initiative"]
                    if latest and workflow["submitted"]
                    else self._budget_projection(budget, [], [])
                )
            item.update(
                workflow=workflow,
                editable=workflow["editable"],
                changeReason=workflow["changeReason"],
            )
        if (budget.owner_email or "").lower() != self.user.email.lower():
            item["editorState"] = None
        return (await self._project_legacy_items([item]))[0]

    async def save_draft(self, budget_id: int, payload: InitiativeDraftUpdateDTO) -> dict:
        budget = await self._scoped_budget(budget_id, writable=True, for_update=True)
        records = await ReferenceRepository(self.session).list_directory(sectors=(budget.sector,))
        directory = {dealer_identity(record): record for record in records}
        active = {key for key, record in directory.items()
                  if distributor_status(record["distributor_status"]) == "active"}
        existing = await self._validate_rows(
            payload.rows, payload.otherBudgets, budget, directory_ids=active,
        )
        if budget.revision != payload.expected_revision:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="项目分配已更新，请刷新后重试"
            )
        async with self.session.begin_nested():
            await self.repository.replace_rows(
                budget, [item.model_dump() for item in payload.rows],
                directory=directory, existing=existing,
            )
            await self.repository.replace_other(
                budget_id, [item.model_dump() for item in payload.otherBudgets]
            )
            budget.revision += 1
            budget.status = 0
            if "editorState" in payload.model_fields_set:
                budget.editor_state = (
                    payload.editorState.model_dump(
                        mode="json",
                        exclude=(
                            {"trial"}
                            if "trial" not in payload.editorState.model_fields_set else set()
                        ),
                    )
                    if payload.editorState is not None else None
                )
                if (budget.editor_state and payload.editorState
                        and payload.editorState.trial and budget.editor_state.get("trial")):
                    for key in ("dimension", "dimensionValues"):
                        if key not in payload.editorState.trial.model_fields_set:
                            budget.editor_state["trial"].pop(key, None)
            if budget.planning_version_id:
                planning = PlanningService(self.session, self.user)
                workflow = await planning.ensure_state(budget.id)
                workflow.change_reason = payload.changeReason.strip()
                version = await planning.version(budget.planning_version_id)
                version.revision += 1
            budget.allocate_budget_amount = sum(
                (item.amount for item in payload.rows), Decimal("0")
            ) + sum((item.amount for item in payload.otherBudgets), Decimal("0"))
            self.repository.add_log(
                budget_id, "DRAFT_SAVE", self.user.email, None, {"revision": budget.revision}
            )
            await self.session.flush()
        await self.session.commit()
        return await self.get_draft(budget_id)

    async def publish(self, budget_id: int, payload: PublishDTO) -> dict:
        budget = await self._scoped_budget(budget_id, writable=True, for_update=True)
        if budget.revision != payload.expected_revision:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="项目分配已更新，请刷新后重试"
            )
        rows, other = (
            await self.repository.rows_for(budget_id),
            await self.repository.other_for(budget_id),
        )
        await self._validate_version_dealer_scope(
            budget, {item.history_key or item.distributor_code for item in rows}
        )
        if budget.planning_version_id:
            if any(
                item.sector != budget.sector or item.department != budget.department
                for item in rows
            ):
                raise HTTPException(422, "名单所属业务线或部门与项目不一致，请核对后重新保存")
        total = sum((item.distributor_budget_amount for item in rows), Decimal("0")) + sum(
            (item.amount for item in other), Decimal("0")
        )
        if total != budget.plan_budget_amount:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="同步前经销商及其他预算之和必须等于总预算",
            )
        if not budget.planning_version_id and any(
            item.amount and not (item.note or "").strip() for item in other
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="非零其他预算必须填写说明"
            )
        submission_reason = payload.note.strip()
        if budget.planning_version_id:
            planning = PlanningService(self.session, self.user)
            workflow = await planning.ensure_state(budget.id)
            submission_reason = submission_reason or workflow.change_reason.strip()
            if len(submission_reason) > 160:
                raise HTTPException(422, "本版调整依据最多 160 字")
            config = await self.repository.config()
            from app.core.resource_access import validate_submission_reasons

            try:
                validate_submission_reasons(
                    config.budget_reasons if config else default_budget_reasons(), other
                )
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        publication_number = await self.repository.next_publication_number(budget_id)
        initiative = self._budget_projection(budget, rows, other)
        # Editor progress belongs to the working draft, not the submitted snapshot.
        initiative.pop("editorState", None)
        if budget.planning_version_id:
            initiative["changeReason"] = submission_reason
        config = await self.repository.config()
        reference = await self._reference_metadata(budget.planning_year)
        async with self.session.begin_nested():
            budget.status = 1
            publication = WorkspacePublicationDO(
                budget_id=budget_id,
                department=budget.department,
                publication_number=publication_number,
                published_revision=budget.revision,
                snapshot={
                    "initiative": initiative,
                    "reference": reference,
                    "guideVersion": (config.guide if config else {}).get("version", 0),
                },
                note=submission_reason or None,
            )
            self.session.add(publication)
            self.repository.add_log(
                budget_id,
                "PUBLISH",
                self.user.email,
                None,
                {"revision": budget.revision},
                payload.note,
            )
            await self.session.flush()
            if budget.planning_version_id:
                planning = PlanningService(self.session, self.user)
                workflow = await planning.ensure_state(budget.id)
                workflow.publication_id = publication.id
                workflow.change_reason = submission_reason
                workflow.requires_resubmission = False
                workflow.return_reason = None
                workflow.confirmed_publication_id = None
                workflow.confirmed_by = None
                workflow.confirmed_at = None
                version = await planning.version(budget.planning_version_id)
                version.revision += 1
        await self.session.commit()
        result = self._publication(publication)
        if budget.planning_version_id:
            result["initiative"]["workflow"] = await PlanningService(
                self.session, self.user
            ).workflow(budget)
        result["initiative"] = (await self._project_legacy_items([result["initiative"]]))[0]
        return result

    async def publications(self, budget_id: int) -> list[dict]:
        budget = await self._scoped_budget(budget_id, writable=False, publications=True)
        if self.user.role in {"management", "lead"} and budget.planning_version_id:
            planning = PlanningService(self.session, self.user)
            workflow = await planning.workflow(budget)
            if not workflow["confirmed"] and self.user.role == "management":
                return []
            if not workflow["submitted"]:
                return []
            item = await self.session.get(WorkspacePublicationDO, int(workflow["publicationId"]))
            result = (
                [self._publication(item)]
                if item is not None and self._publication_in_scope(item) else []
            )
            return await self._project_legacy_publications(result)
        if self.user.role == "management" and not budget.planning_version_id:
            exists = await self.session.scalar(
                select(PlanningVersionDO.id)
                .where(PlanningVersionDO.planning_year == budget.planning_year)
                .limit(1)
            )
            if exists:
                return []
        return await self._project_legacy_publications([
            self._publication(item) for item in await self.repository.publications_for(budget_id)
            if self._publication_in_scope(item)
        ])

    def _publication_in_scope(self, publication: WorkspacePublicationDO) -> bool:
        return self.user.role != "management" or (
            publication.snapshot.get("initiative", {}).get("sector") in self.user.sectors
        )

    async def _project_legacy_publications(self, publications: list[dict]) -> list[dict]:
        config = await self.repository.config()
        aliases = (config.reference or {}).get("departmentAliases", {}) if config else {}
        initiatives = await self._project_legacy_items([
            item["initiative"] for item in publications
        ])
        return [dict(item, department=aliases.get(item["department"], item["department"]),
                     initiative=initiative) for item, initiative in zip(
            publications, initiatives, strict=True,
        )]

    @staticmethod
    def _project_department(initiative: dict, aliases: dict) -> dict:
        department = initiative.get("department")
        if department:
            return {**initiative, "department": aliases.get(department, department)}
        return initiative

    async def _project_legacy_items(self, initiatives: list[dict]) -> list[dict]:
        config = await self.repository.config()
        aliases = (config.reference or {}).get("departmentAliases", {}) if config else {}
        initiatives = [self._project_department(item, aliases) for item in initiatives]
        sectors = tuple({str(item.get("sector")) for item in initiatives if item.get("sector")})
        if not sectors or not any(item.get("rows") or item.get("selected") for item in initiatives):
            return initiatives
        # The caller has already checked the initiative's visibility and scope.
        records = await ReferenceRepository(self.session).list_directory(sectors=sectors)
        dealers = self._directory_dealers(records)
        return [self._active_roster(item, dealers) for item in initiatives]

    @staticmethod
    def _directory_dealers(records: Iterable[Mapping]) -> list[dict]:
        return [
            {"id": dealer_identity(row), "code": str(row["distributor_code"]),
             "sector": row["sector"], "sd": row["sd"], "rsm": row["rsm"],
             "status": distributor_status(row["distributor_status"])}
            for row in records
        ]

    @classmethod
    def _active_roster(cls, initiative: dict, dealers: list[dict]) -> dict:
        result = cls._project_dealer_identities(initiative, dealers)
        active = {d["id"]: d for d in dealers
                  if d["sector"] == initiative.get("sector") and d.get("status") == "active"}
        by_id = {r["dealerId"]: r for r in result["rows"]}
        ordered = result.get("selected")
        ids = [key for key in dict.fromkeys(ordered if isinstance(ordered, list) else by_id)
               if key in active]
        if set(ids) != set(by_id) and result.get("editorState"):
            result["editorState"] = {**result["editorState"], "trial": None}
        result["rows"] = [
            by_id[key] if key in by_id else {
                "dealerId": key, "dealerCode": active[key]["code"], "sd": active[key].get("sd"),
                "rsm": active[key].get("rsm"), "amount": 0, "note": "",
            } for key in ids
        ]
        if isinstance(ordered, list):
            result["selected"] = ids
        return result

    @staticmethod
    def _project_dealer_identities(initiative: dict, dealers: list[dict]) -> dict:
        sector = str(initiative.get("sector") or "").strip()
        index: dict[str, dict[str, dict]] = {}
        for dealer in dealers:
            if not sector or str(dealer.get("sector") or "").strip() != sector:
                continue
            code = str(dealer.get("code") or "").strip()
            if code:
                index.setdefault(code, {})[str(dealer["id"])] = dealer
        rows = [dict(row) for row in initiative.get("rows", [])]
        candidates: list[dict | None] = []
        for row in rows:
            identity = str(row.get("dealerId") or "")
            matches = index.get(str(row.get("dealerCode") or identity).strip(), {})
            candidate = (
                next(iter(matches.values()))
                if identity and not identity.startswith("history:") and len(matches) == 1 else None
            )
            if candidate and any(
                str(row.get(key) or "").strip()
                and str(row[key]).strip() != str(candidate.get(key) or "").strip()
                for key in ("sd", "rsm")
            ):
                candidate = None
            candidates.append(candidate)
        projected_ids = Counter(
            candidate["id"] if candidate else row.get("dealerId")
            for row, candidate in zip(rows, candidates, strict=True)
        )
        aliases = {}
        for row, candidate in zip(rows, candidates, strict=True):
            if candidate and projected_ids[candidate["id"]] == 1:
                aliases[str(row["dealerId"])] = candidate["id"]
                row.update(
                    dealerId=candidate["id"], dealerCode=candidate["code"],
                    sd=row.get("sd") or candidate.get("sd"),
                    rsm=row.get("rsm") or candidate.get("rsm"),
                )
        result = {**initiative, "rows": rows}
        if isinstance(initiative.get("selected"), list):
            # Some legacy snapshots store an authoritative roster separately.
            # Keep its order and membership aligned with projected allocation IDs.
            original_ids = {str(row.get("dealerId")) for row in initiative.get("rows", [])}
            selected = initiative["selected"]
            proposed = []
            for value in selected:
                identity = str(value)
                matches = index.get(identity.strip(), {})
                if identity in aliases:
                    proposed.append(aliases[identity])
                elif identity not in original_ids and not identity.startswith("history:") \
                        and len(matches) == 1:
                    proposed.append(next(iter(matches)))
                else:
                    proposed.append(value)
            counts = Counter(proposed)
            result["selected"] = [
                new if counts[new] == 1 else old
                for old, new in zip(selected, proposed, strict=True)
            ]
        return result

    async def _scoped_budget(
        self,
        budget_id: int,
        writable: bool,
        for_update: bool = False,
        publications: bool = False,
    ) -> BudgetDO:
        allowed = {"owner", "lead"}
        if not writable:
            allowed.add("admin")
        if publications:
            allowed.add("management")
        if self.user.role not in allowed:
            raise HTTPException(status_code=403, detail="当前角色不能访问此数据")
        department, sector, owner = self._scope()
        budget = await self.repository.get_scoped_budget(
            budget_id, None, department, sector, owner, False
        )
        if budget is None:
            raise HTTPException(status_code=404, detail="Initiative 不存在或不在当前权限范围")
        planning = PlanningService(self.session, self.user)
        version = None
        if budget.planning_version_id:
            version = await planning.read_guard(budget)
        if for_update or budget.planning_version_id:
            # Refresh after obtaining the version lock: ownership may have changed while waiting.
            budget = await self.repository.get_scoped_budget(
                budget_id, None, department, sector, owner, True
            )
            if budget is None:
                raise HTTPException(409, "项目归属或状态已变化，请刷新后重试")
        # Recheck scope after the locked refresh; reuse the version lock already held above.
        if budget.planning_version_id and not planning.permitted(budget):
            raise HTTPException(404, "Initiative 不在当前授权范围")
        if budget.planning_version_id and (
            version is None or version.id != budget.planning_version_id
        ):
            version = await planning.read_guard(budget)
        if writable:
            if (budget.owner_email or "").lower() != self.user.email.lower():
                raise HTTPException(status_code=403, detail="仅当前 Initiative 的 Owner 可编辑")
            await planning.writable(budget, version)
        return budget

    def _matches(self, budget: BudgetDO) -> bool:
        if self.user.role == "owner":
            return (
                budget.owner_email == self.user.email and budget.department in self.user.departments
            )
        return budget.department in self.user.departments

    def _scope(
        self,
    ) -> tuple[tuple[str, ...] | None, tuple[str, ...] | None, str | None]:
        if self.user.role == "owner":
            return self.user.departments, None, self.user.email
        if self.user.role == "lead":
            return self.user.departments, None, None
        if self.user.role == "management":
            return None, self.user.sectors, None
        return None, None, None

    async def identity(self) -> dict:
        return await self._profile_identity()

    async def _profile_identity(self) -> dict:
        permission = await self.repository.get_permission(self.user.email)
        config = await self.repository.config()
        expense_access = historical_resource_access(
            self.user,
            config.department_resources if config else None,
            reference=config.reference if config else None,
        )
        return {
            **self._identity(),
            "userId": str(permission.id) if permission else None,
            "roles": [self.user.role],
            "adminContacts": await self.repository.administrator_contacts(),
            "historyExpenseResources": expense_access["resources"],
        }

    def _identity(self) -> dict:
        return {
            "key": self.user.email,
            "email": self.user.email,
            "role": self.user.role,
            "department": list(self.user.departments),
            "sectors": list(self.user.sectors),
            "ownerId": self.user.email,
            "label": self.user.display_name,
            "affiliation_sector": self.user.affiliation_sector,
            "affiliation_department": self.user.affiliation_department,
            "history_resources": self.user.history_resources,
            "preview": {
                "readOnly": True,
                "actorEmail": self.user.preview_actor_email,
                "actorLabel": self.user.preview_actor_label,
            }
            if self.user.preview_actor_email
            else None,
        }

    @staticmethod
    def _budget_projection(
        budget: BudgetDO,
        rows: list,
        other: list,
        publication: WorkspacePublicationDO | None = None,
    ) -> dict:
        revision = budget.revision
        return {
            "id": str(budget.id),
            "planningVersionId": budget.planning_version_id,
            "initiativeKey": budget.initiative_key,
            "enabled": budget.enabled,
            "name": budget.initiative_name,
            "resourceType": budget.resource_type,
            "sector": budget.sector,
            "department": budget.department,
            "ownerId": budget.owner_email,
            "budget": float(budget.plan_budget_amount),
            "rows": [
                {
                    "dealerId": row.history_key or row.distributor_code,
                    "dealerCode": row.distributor_code,
                    "sd": row.sd,
                    "rsm": row.rsm,
                    "amount": float(row.distributor_budget_amount),
                    "note": row.description,
                }
                for row in rows
            ],
            "otherBudgets": [
                {
                    "id": str(row.id),
                    "reasonId": row.reason_id,
                    "amount": float(row.amount),
                    "note": row.note,
                }
                for row in other
            ],
            "revision": revision,
            "editorState": budget.editor_state,
            "publishedRevision": publication.published_revision if publication else None,
            "publishedAt": iso_timestamp(publication.created_at) if publication else None,
            "reserve": float(
                sum((row.amount for row in other if row.reason_id == "reserve"), Decimal("0"))
            ),
            "nonDealer": float(
                sum((row.amount for row in other if row.reason_id != "reserve"), Decimal("0"))
            ),
            "status": "completed" if budget.status == 1 else "draft",
            "savedAt": iso_timestamp(budget.updated_at),
        }

    @staticmethod
    def _publication(item: WorkspacePublicationDO) -> dict:
        initiative = dict(item.snapshot.get("initiative", {}))
        initiative.update(
            status="completed",
            publishedRevision=item.published_revision,
            publishedAt=iso_timestamp(item.created_at),
        )
        return {
            "id": str(item.id),
            "initiativeId": str(item.budget_id),
            "department": item.department,
            "number": item.publication_number,
            "createdAt": iso_timestamp(item.created_at),
            "publishedAt": iso_timestamp(item.created_at),
            "publishedRevision": item.published_revision,
            "initiative": initiative,
            "reference": item.snapshot.get("reference", {}),
            "guideVersion": item.snapshot.get("guideVersion", 0),
            "note": item.note,
        }

    @staticmethod
    def _user(item: UserPermissionDO) -> dict:
        return {
            "email": item.email,
            "label": item.display_name,
            "sector": list(item.sector or []),
            "enabled": item.enabled,
            "role": item.role,
            "affiliation_sector": item.affiliation_sector,
            "affiliation_department": item.affiliation_department,
            "history_resources": item.history_resources,
            "department": departments(item.department),
        }

    async def _validate_rows(
        self, rows: list, other: list, budget: BudgetDO, *, directory_ids: set[str] | None = None,
    ) -> list[BudgetDistributorDO]:
        if budget.planning_version_id and any(
            item.amount != item.amount.to_integral_value() for item in [*rows, *other]
        ):
            raise HTTPException(422, "分配和预留必须为非负整数元")
        if len({item.dealerId for item in rows}) != len(rows):
            raise HTTPException(status_code=422, detail="经销商编码不能重复")
        existing = await self.repository.rows_for(budget.id)
        existing_ids = {item.history_key or item.distributor_code for item in existing}
        if not budget.planning_version_id:
            projected = (await self._project_legacy_items([
                self._budget_projection(budget, existing, []),
            ]))[0]
            existing_ids.update(row["dealerId"] for row in projected["rows"])
        requested_ids = {item.dealerId for item in rows}
        await self._validate_version_dealer_scope(budget, requested_ids, directory_ids)
        new_ids = requested_ids - existing_ids
        active_directory_ids = (
            await self.directory_service.distributor_codes((budget.sector,)) if new_ids else set()
        )
        if not new_ids.issubset(active_directory_ids):
            raise HTTPException(
                status_code=422, detail="新增经销商必须属于本项目业务线且状态为 active"
            )
        config = await self.repository.config()
        allowed = {
            str(item.get("id"))
            for item in (config.budget_reasons if config else default_budget_reasons())
            if item.get("enabled", True)
        }
        previous = {str(item.id): item for item in await self.repository.other_for(budget.id)}
        for item in other:
            old = previous.get(str(item.id))
            unchanged = (
                old
                and old.reason_id == item.reasonId
                and old.amount == item.amount
                and (old.note or "") == (item.note or "")
            )
            if item.reasonId not in allowed and not unchanged:
                raise HTTPException(
                    status_code=422, detail="其他预算原因不可用；停用原因仅可保留原有行或删除"
                )
        return existing

    async def _validate_version_dealer_scope(
        self, budget: BudgetDO, dealer_ids: set[str], permitted_ids: set[str] | None = None,
    ) -> None:
        """Recheck the complete roster, including previously saved rows."""
        if not dealer_ids:
            return
        from app.core.dealer_identity import dealer_identity
        from app.repositories.reference_repository import ReferenceRepository

        if permitted_ids is None:
            records = await ReferenceRepository(self.session).list_directory(
                sectors=(budget.sector,),
            )
            permitted_ids = {dealer_identity(record) for record in records
                             if distributor_status(record["distributor_status"]) == "active"}
        if not dealer_ids.issubset(permitted_ids):
            raise HTTPException(422, "经销商名单仅允许当前业务线的 active 经销商，请核对名单")

    @staticmethod
    def _publication_map(publications: list[WorkspacePublicationDO]) -> dict:
        grouped: dict[str, list[dict]] = {}
        for item in publications:
            grouped.setdefault(str(item.budget_id), []).append(WorkspaceService._publication(item))
        return grouped

    @staticmethod
    def _audit(item: BudgetChangeLogDO) -> dict:
        actions = {
            "DRAFT_SAVE": "save_initiative",
            "PUBLISH": "publish_initiative",
            "ADMIN_UPDATE": "import_admin_configuration",
            "ADMIN_CREATE": "set_budget",
            "ADMIN_EDIT": "edit_admin_budget",
            "ADMIN_DELETE": "delete_admin_budget",
            "CONFIG_UPDATE": "set_guide",
            "REFERENCE_IMPORT": "change_reference",
            "USER_CREATE": "create_user",
            "USER_UPDATE": "update_user",
            "USER_DELETE": "delete_user",
            "PROMPT_UPDATE": "set_analysis_prompt",
        }
        return {
            "id": str(item.id),
            "createdAt": iso_timestamp(item.changed_at),
            "actor": {"label": item.operator_id, "role": ""},
            "action": actions.get(item.operation_type, item.operation_type),
            "object": str(item.budget_id) if item.budget_id else "工作台配置",
            "detail": item.operation_note or str(item.after_data or {}),
            "budgetId": str(item.budget_id),
            "operation": item.operation_type,
            "operator": item.operator_id,
            "at": iso_timestamp(item.changed_at),
            "note": item.operation_note,
        }
