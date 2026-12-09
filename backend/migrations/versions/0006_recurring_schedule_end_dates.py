"""Allow completed recurrence cursors to advance beyond their end date."""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("valid_recurring_end_date", "recurring_transactions", type_="check")


def downgrade():
    # This can fail if the database contains completed schedules whose cursor
    # has already advanced beyond end_date; those rows need an explicit plan.
    op.create_check_constraint(
        "valid_recurring_end_date",
        "recurring_transactions",
        "end_date IS NULL OR end_date >= next_due",
    )
