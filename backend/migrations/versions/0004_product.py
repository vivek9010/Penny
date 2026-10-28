"""Product tables; preserve existing workspace data."""
from alembic import op
import sqlalchemy as sa
revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("transactions", sa.Column("category_source", sa.String(20), nullable=False, server_default="manual"))
    op.add_column("transactions", sa.Column("import_key", sa.String(64), nullable=True))
    op.create_unique_constraint("uq_transaction_import_key", "transactions", ["import_key"])
    op.create_table("budgets", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False), sa.Column("category_id", sa.Uuid(), nullable=False), sa.Column("month", sa.String(7), nullable=False), sa.Column("currency", sa.String(3), nullable=False), sa.Column("amount", sa.Numeric(14,2), nullable=False), sa.UniqueConstraint("workspace_id","category_id","month","currency"), sa.CheckConstraint("amount > 0"), sa.ForeignKeyConstraint(["category_id","workspace_id"],["categories.id","categories.workspace_id"]))
    op.create_table("merchant_rules", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False), sa.Column("merchant", sa.String(200), nullable=False), sa.Column("category_id", sa.Uuid(), nullable=False), sa.UniqueConstraint("workspace_id","merchant"), sa.ForeignKeyConstraint(["category_id","workspace_id"],["categories.id","categories.workspace_id"]))
    op.create_table("login_sessions", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False))

def downgrade():
    op.drop_table("login_sessions")
    op.drop_table("merchant_rules")
    op.drop_table("budgets")
    op.drop_constraint("uq_transaction_import_key", "transactions")
    op.drop_column("transactions", "import_key")
    op.drop_column("transactions", "category_source")
