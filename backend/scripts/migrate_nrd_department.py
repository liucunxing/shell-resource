"""One-time department identity repair. Defaults to a rolled-back rehearsal.

The database target must be named explicitly. Backups include personal data and must
remain in the ignored local cache. Immutable publications and change logs are untouched.
"""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings

OLD, NEW = "CAPEX", "NRD"


def rename_keys(mapping: dict) -> dict:
    result = {}
    for key, value in mapping.items():
        parts = key.split("|")
        if parts[-1] == OLD:
            parts[-1] = NEW
        target = "|".join(parts)
        if target in result:
            raise ValueError(f"Conflicting department configuration: {target}")
        result[target] = value
    return result


async def run(args: argparse.Namespace) -> None:
    if args.apply and not args.runtime_ready:
        raise ValueError("The compatible application release must be ready before applying")
    url = make_url(get_settings().database_url.get_secret_value()).set(database=args.database)
    if url.get_backend_name() != "postgresql" or args.database != "resource_studio":
        raise ValueError("The explicit target must be the resource_studio PostgreSQL database")
    engine = create_async_engine(url, connect_args={"timeout": 10}, hide_parameters=True)
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                await conn.execute(text("SET LOCAL lock_timeout = '3s'"))
                await conn.execute(
                    text(
                        "LOCK TABLE data.workspace_config, data.user_permissions, "
                        "data.budgets, data.budgets_distributor, data.workspace_publications "
                        "IN SHARE ROW EXCLUSIVE MODE"
                    )
                )
                config = (
                    (
                        await conn.execute(
                            text(
                                "SELECT reference, department_resources, revision "
                                "FROM data.workspace_config "
                                "WHERE id=1 FOR UPDATE"
                            )
                        )
                    )
                    .mappings()
                    .one()
                )
                reference = dict(config["reference"] or {})
                catalog = reference.get("organizationCatalog") or {}
                entries = catalog.get("departments") or []
                old = [x for x in entries if x.get("key") == OLD]
                if (
                    len(old) != 1
                    or old[0].get("label") != NEW
                    or any(x.get("key") == NEW for x in entries)
                ):
                    raise ValueError("Catalog is not the expected CAPEX code / NRD label state")
                collision = await conn.scalar(
                    text("""
                    SELECT count(*) FROM data.budgets a JOIN data.budgets b
                    ON a.id<>b.id AND a.department=:old AND b.department=:new
                    AND a.planning_version_id IS NOT DISTINCT FROM b.planning_version_id
                    AND a.sector=b.sector AND a.resource_type=b.resource_type
                    AND a.initiative_name=b.initiative_name
                """),
                    {"old": OLD, "new": NEW},
                )
                if collision:
                    raise ValueError("Projects collide after renaming; no changes made")
                duplicate_scopes = await conn.scalar(text("""
                    SELECT count(*) FROM data.user_permissions
                    WHERE :old=ANY(department) AND :new=ANY(department)
                """), {"old": OLD, "new": NEW})
                if duplicate_scopes:
                    raise ValueError("A user already has both department codes")
                queries = {
                    "config": "SELECT * FROM data.workspace_config WHERE id=1",
                    "users": "SELECT * FROM data.user_permissions WHERE :old=ANY(department) "
                    "OR affiliation_department=:old",
                    "budgets": "SELECT * FROM data.budgets WHERE department=:old",
                    "allocations": "SELECT * FROM data.budgets_distributor WHERE department=:old",
                    "publications": "SELECT * FROM data.workspace_publications "
                    "WHERE department=:old",
                }
                backup = {}
                for key, query in queries.items():
                    backup[key] = [
                        dict(row)
                        for row in (
                            await conn.execute(
                                text(query),
                                {"old": OLD} if ":old" in query else {},
                            )
                        ).mappings()
                    ]
                catalog = {
                    **catalog,
                    "departments": [
                        {**entry, "key": NEW, "label": NEW} if entry.get("key") == OLD else entry
                        for entry in entries
                    ],
                }
                history = dict(reference.get("historyResourcesByDepartment") or {})
                history = rename_keys(history)
                history.setdefault(NEW, ["Capex"])
                aliases = dict(reference.get("departmentAliases") or {})
                if OLD in aliases and aliases[OLD] != NEW:
                    raise ValueError("Existing historical department alias conflicts")
                aliases[OLD] = NEW
                reference.update(
                    organizationCatalog=catalog,
                    historyResourcesByDepartment=history,
                    departmentAliases=aliases,
                )
                display = dict(reference.get("displaySettings") or {})
                colors = dict(display.get("legendColors") or {})
                if "departments" in colors:
                    colors["departments"] = rename_keys(colors["departments"])
                    display["legendColors"] = colors
                    reference["displaySettings"] = display
                resource_mapping = rename_keys(dict(config["department_resources"] or {}))
                if args.apply:
                    directory = (
                        Path(__file__).resolve().parents[2] / ".cache" / "nrd-department-backups"
                    )
                    directory.mkdir(parents=True, exist_ok=True)
                    filename = (
                        directory / f"resource_studio_{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}.json"
                    )
                    with filename.open("x", encoding="utf-8") as f:
                        json.dump(backup, f, ensure_ascii=False, default=str)
                    print("Backup created:", filename)
                await conn.execute(
                    text("""
                    UPDATE data.user_permissions SET
                    department=array_replace(department,:old,:new),
                    affiliation_department=CASE WHEN affiliation_department=:old
                                                THEN :new ELSE affiliation_department END
                    WHERE :old=ANY(department) OR affiliation_department=:old
                """),
                    {"old": OLD, "new": NEW},
                )
                for table in ("budgets", "budgets_distributor"):
                    await conn.execute(
                        text(f"UPDATE data.{table} SET department=:new WHERE department=:old"),
                        {"old": OLD, "new": NEW},
                    )
                for key, table in (("budgets", "budgets"), ("allocations", "budgets_distributor")):
                    ids = [row["id"] for row in backup[key]]
                    changed = await conn.scalar(text(
                        f"SELECT count(*) FROM data.{table} "
                        "WHERE id=ANY(:ids) AND department=:new"
                    ), {"ids": ids, "new": NEW}) if ids else 0
                    if changed != len(ids):
                        raise ValueError(f"Department verification failed for {table}")
                for key, table in (("users", "user_permissions"), ("budgets", "budgets"),
                                   ("allocations", "budgets_distributor"),
                                   ("publications", "workspace_publications")):
                    originals = backup[key]
                    if not originals:
                        continue
                    current = (await conn.execute(text(
                        f"SELECT * FROM data.{table} WHERE id=ANY(:ids)"
                    ), {"ids": [row["id"] for row in originals]})).mappings().all()
                    by_id = {row["id"]: dict(row) for row in current}
                    for original in originals:
                        expected = dict(original)
                        if key == "users":
                            expected["department"] = [
                                NEW if dep == OLD else dep for dep in expected["department"]
                            ]
                            if expected["affiliation_department"] == OLD:
                                expected["affiliation_department"] = NEW
                        elif key != "publications":
                            expected["department"] = NEW
                        if by_id.get(original["id"]) != expected:
                            raise ValueError(f"Unexpected record change in {table}")
                await conn.execute(
                    text("""
                    UPDATE data.workspace_config SET reference=CAST(:reference AS json),
                    department_resources=CAST(:resources AS json), revision=revision+1 WHERE id=1
                """),
                    {"reference": json.dumps(reference), "resources": json.dumps(resource_mapping)},
                )
                counts = {key: len(value) for key, value in backup.items()}
                await conn.execute(
                    text("""
                    INSERT INTO data.budget_change_logs
                    (budget_id,operation_type,operator_id,before_data,after_data,operation_note)
                    VALUES (0,'CONFIG_UPDATE','department-migration',CAST(:before AS json),
                            CAST(:after AS json),:note)
                """),
                    {
                        "before": json.dumps({"departmentCode": OLD}),
                        "after": json.dumps({"departmentCode": NEW, "counts": counts}),
                        "note": "部门编码迁移；保留历史提交快照和原始审计",
                    },
                )
                print("Affected rows:", counts)
                if args.apply:
                    await tx.commit()
                    print("Committed")
                else:
                    await tx.rollback()
                    print("Rehearsal rolled back")
            except BaseException:
                await tx.rollback()
                raise
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--runtime-ready", action="store_true")
    asyncio.run(run(parser.parse_args()))
