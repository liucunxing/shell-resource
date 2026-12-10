"""Keep removed initiatives and their history outside active project lists."""
from alembic import op

revision = "20261210_01"
down_revision = "20261123_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("ALTER TABLE data.budgets ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ")
    op.execute("DROP INDEX IF EXISTS data.ux_budgets_version_business")
    op.execute("""CREATE UNIQUE INDEX ux_budgets_version_business
        ON data.budgets(planning_version_id, sector, department, resource_type, initiative_name)
        WHERE planning_version_id IS NOT NULL AND deleted_at IS NULL""")


def downgrade() -> None:
    raise RuntimeError("Cannot downgrade without resolving removed initiative business keys")
