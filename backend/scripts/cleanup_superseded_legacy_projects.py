"""Clean approved unversioned projects superseded by versioned copies.

Rehearse first. The confirmation digest binds the subsequent transaction to the
exact rows reviewed. Local backup files contain business data and stay ignored.
"""
import argparse
import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings

TABLES = {
    "budgets": "id",
    "budgets_distributor": "budget_id",
    "other_budgets": "budget_id",
    "workspace_publications": "budget_id",
    "initiative_workflows": "budget_id",
    "budget_change_logs": "budget_id",
}


async def run(args: argparse.Namespace) -> None:
    url = make_url(get_settings().database_url.get_secret_value()).set(database=args.database)
    if url.get_backend_name() != "postgresql" or args.database != "resource_studio":
        raise ValueError("Target must be the explicitly named resource_studio PostgreSQL database")
    engine = create_async_engine(url, connect_args={"timeout": 10}, hide_parameters=True)
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                await conn.execute(text("SET LOCAL lock_timeout = '3s'"))
                await conn.execute(text(
                    "LOCK TABLE data.planning_versions, data.budgets, data.budgets_distributor, "
                    "data.other_budgets, data.workspace_publications, data.initiative_workflows, "
                    "data.budget_change_logs IN SHARE ROW EXCLUSIVE MODE"
                ))
                ids = list((await conn.scalars(text("""
                    SELECT b.id FROM data.budgets b
                    WHERE b.planning_version_id IS NULL AND b.deleted_at IS NULL
                      AND EXISTS (SELECT 1 FROM data.planning_versions p
                                  WHERE p.planning_year=b.planning_year)
                      AND EXISTS (SELECT 1 FROM data.budgets v
                                  WHERE v.planning_version_id IS NOT NULL
                                    AND v.planning_year=b.planning_year
                                    AND v.initiative_key=CAST(b.id AS text))
                    ORDER BY b.id
                """))).all())
                if not ids:
                    raise ValueError("No matching legacy records")
                backup = {}
                for table, key in TABLES.items():
                    rows = await conn.execute(text(
                        f"SELECT * FROM data.{table} WHERE {key}=ANY(:ids) ORDER BY id"
                        if table != "initiative_workflows" else
                        "SELECT * FROM data.initiative_workflows "
                        "WHERE budget_id=ANY(:ids) ORDER BY budget_id"
                    ), {"ids": ids})
                    backup[table] = [dict(row) for row in rows.mappings()]
                references = await conn.scalar(text("""
                    SELECT count(*) FROM data.initiative_workflows
                    WHERE budget_id<>ALL(:ids) AND (
                        publication_id IN (SELECT id FROM data.workspace_publications
                                           WHERE budget_id=ANY(:ids)) OR
                        confirmed_publication_id IN (SELECT id FROM data.workspace_publications
                                                     WHERE budget_id=ANY(:ids)))
                """), {"ids": ids})
                if references:
                    raise ValueError("A non-legacy workflow references a legacy publication")
                copies = [dict(row) for row in (await conn.execute(text("""
                    SELECT * FROM data.budgets WHERE planning_version_id IS NOT NULL
                    AND initiative_key=ANY(:keys) ORDER BY id
                """), {"keys": [str(i) for i in ids]})).mappings()]
                counts = {key: len(rows) for key, rows in backup.items()}
                payload = json.dumps({"rows": backup, "copies": copies}, sort_keys=True,
                                     ensure_ascii=False, default=str)
                digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
                print("Scope counts:", counts, "versioned projects preserved:", len(copies))
                print("Confirmation digest:", digest)
                if args.apply:
                    if args.digest != digest:
                        raise ValueError("Rows changed since rehearsal; review and rehearse again")
                    folder = (Path(__file__).resolve().parents[2] / ".cache"
                              / "legacy-project-backups")
                    folder.mkdir(parents=True, exist_ok=True)
                    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
                    filename = folder / f"resource_studio_{stamp}.json"
                    with filename.open("x", encoding="utf-8") as handle:
                        handle.write(payload)
                    print("Backup created:", filename)
                for table in ("initiative_workflows", "budgets_distributor", "other_budgets",
                              "workspace_publications", "budget_change_logs", "budgets"):
                    key = TABLES[table]
                    result = await conn.execute(text(
                        f"DELETE FROM data.{table} WHERE {key}=ANY(:ids)"
                    ), {"ids": ids})
                    if result.rowcount != counts[table]:
                        raise ValueError(f"Unexpected affected count for {table}")
                remaining_copies = [dict(row) for row in (await conn.execute(text("""
                    SELECT * FROM data.budgets WHERE planning_version_id IS NOT NULL
                    AND initiative_key=ANY(:keys) ORDER BY id
                """), {"keys": [str(i) for i in ids]})).mappings()]
                if remaining_copies != copies:
                    raise ValueError("Versioned projects unexpectedly changed")
                await conn.execute(text("""
                    INSERT INTO data.budget_change_logs
                      (budget_id,operation_type,operator_id,before_data,after_data,operation_note)
                    VALUES (0,'LEGACY_CLEANUP','legacy-project-cleanup',NULL,
                            CAST(:counts AS json),:note)
                """), {"counts": json.dumps(counts),
                       "note": "按业务要求清理已被版本项目替代的无版本旧记录及其旧审计"})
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
    parser.add_argument("--digest")
    asyncio.run(run(parser.parse_args()))
