"""Create initial user, category and transaction tables."""
from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("users", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("email", sa.String(320), nullable=False, unique=True), sa.Column("currency", sa.String(3), nullable=False))
    op.create_table("categories", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False), sa.Column("name", sa.String(80), nullable=False), sa.UniqueConstraint("user_id", "name"))
    op.create_index("ix_categories_user_id", "categories", ["user_id"])
    op.create_table("transactions", sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False), sa.Column("category_id", sa.Uuid(), sa.ForeignKey("categories.id")), sa.Column("amount", sa.Numeric(14,2), nullable=False), sa.Column("currency", sa.String(3), nullable=False), sa.Column("date", sa.Date(), nullable=False), sa.Column("merchant", sa.String(200), nullable=False), sa.Column("description", sa.String(1000), nullable=False), sa.Column("kind", sa.String(16), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.CheckConstraint("amount > 0", name="positive_amount"), sa.CheckConstraint("kind IN ('expense','income','transfer','refund')", name="valid_kind"))
    op.create_index("ix_transactions_user_id", "transactions", ["user_id"])

def downgrade():
    op.drop_table("transactions")
    op.drop_table("categories")
    op.drop_table("users")
