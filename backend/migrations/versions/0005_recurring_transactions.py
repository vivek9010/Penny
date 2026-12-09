"""Add recurring transaction schedules without changing ledger entries."""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "recurring_transactions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("merchant", sa.String(200), nullable=False),
        sa.Column("description", sa.String(1000), nullable=False, server_default=""),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("cadence", sa.String(8), nullable=False),
        sa.Column("next_due", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("anchor_day", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("amount > 0", name="positive_recurring_amount"),
        sa.CheckConstraint("kind IN ('expense','income','refund','transfer')", name="valid_recurring_kind"),
        sa.CheckConstraint("cadence IN ('weekly','monthly')", name="valid_recurring_cadence"),
        sa.CheckConstraint("anchor_day BETWEEN 1 AND 31", name="valid_recurring_anchor_day"),
        sa.CheckConstraint("end_date IS NULL OR end_date >= next_due", name="valid_recurring_end_date"),
        sa.ForeignKeyConstraint(["category_id", "workspace_id"], ["categories.id", "categories.workspace_id"], name="fk_recurring_category_workspace"),
    )
    op.create_index("ix_recurring_workspace_due", "recurring_transactions", ["workspace_id", "active", "next_due"])


def downgrade():
    op.drop_index("ix_recurring_workspace_due", table_name="recurring_transactions")
    op.drop_table("recurring_transactions")
