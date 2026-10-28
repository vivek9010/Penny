
"""Add workspace ownership and membership foundation."""

import uuid

from alembic import op
import sqlalchemy as sa


revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    # Create workspaces.
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("workspace_type", sa.String(16), nullable=False),
        sa.Column(
            "created_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "workspace_type IN ('personal', 'household', 'business')",
            name="valid_workspace_type",
        ),
    )

    # Create workspace memberships.
    op.create_table(
        "workspace_memberships",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column(
            "joined_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "workspace_id", "user_id",
            name="uq_workspace_membership",
        ),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'member', 'viewer')",
            name="valid_membership_role",
        ),
    )

    # Create workspace invitations.
    op.create_table(
        "workspace_invitations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("invited_email", sa.String(320), nullable=False),
        sa.Column("token_hash", sa.String(128), nullable=False, unique=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column(
            "invited_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('admin', 'member', 'viewer')",
            name="valid_invitation_role",
        ),
    )

    bind = op.get_bind()

    # Create one personal workspace and owner membership per existing user.
    users = bind.execute(sa.text("SELECT id FROM users")).fetchall()

    for row in users:
        user_id = row[0]
        workspace_id = uuid.uuid4()

        bind.execute(
            sa.text(
                """
                INSERT INTO workspaces
                    (id, name, workspace_type, created_by_user_id)
                VALUES (:id, 'Personal', 'personal', :user_id)
                """
            ),
            {"id": workspace_id, "user_id": user_id},
        )

        bind.execute(
            sa.text(
                """
                INSERT INTO workspace_memberships
                    (id, workspace_id, user_id, role)
                VALUES (:id, :workspace_id, :user_id, 'owner')
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "user_id": user_id,
            },
        )

    # Add nullable ownership columns before backfilling existing records.
    op.add_column(
        "categories",
        sa.Column("workspace_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "categories",
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "transactions",
        sa.Column("workspace_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "transactions",
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
    )

    # Map each existing category and transaction to its user's personal workspace.
    for table in ("categories", "transactions"):
        bind.execute(
            sa.text(
                f"""
                UPDATE {table} AS record
                SET workspace_id = workspace.id,
                    created_by_user_id = record.user_id
                FROM workspaces AS workspace
                WHERE workspace.created_by_user_id = record.user_id
                  AND workspace.workspace_type = 'personal'
                """
            )
        )

    # Abort instead of allowing records with missing ownership.
    for table in ("categories", "transactions"):
        unmapped = bind.execute(
            sa.text(
                f"""
                SELECT COUNT(*) FROM {table}
                WHERE workspace_id IS NULL
                   OR created_by_user_id IS NULL
                """
            )
        ).scalar_one()

        if unmapped:
            raise RuntimeError(
                f"Cannot migrate: {unmapped} {table} rows lack workspace ownership."
            )

    # Remove the existing user-based constraints and indexes.
    op.drop_constraint(
        "categories_user_id_fkey", "categories", type_="foreignkey"
    )
    op.drop_constraint(
        "categories_user_id_name_key", "categories", type_="unique"
    )
    op.drop_index("ix_categories_user_id", table_name="categories")

    op.drop_constraint(
        "transactions_user_id_fkey", "transactions", type_="foreignkey"
    )
    op.drop_constraint(
        "transactions_category_id_fkey",
        "transactions",
        type_="foreignkey",
    )
    op.drop_index("ix_transactions_user_id", table_name="transactions")

    op.drop_column("categories", "user_id")
    op.drop_column("transactions", "user_id")

    # Require ownership and creator values.
    for table in ("categories", "transactions"):
        op.alter_column(table, "workspace_id", nullable=False)
        op.alter_column(table, "created_by_user_id", nullable=False)

    op.create_foreign_key(
        "categories_workspace_id_fkey",
        "categories", "workspaces",
        ["workspace_id"], ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "categories_created_by_user_id_fkey",
        "categories", "users",
        ["created_by_user_id"], ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "transactions_workspace_id_fkey",
        "transactions", "workspaces",
        ["workspace_id"], ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "transactions_created_by_user_id_fkey",
        "transactions", "users",
        ["created_by_user_id"], ["id"],
        ondelete="RESTRICT",
    )

    # Ensure a transaction cannot use a category from another workspace.
    op.create_unique_constraint(
        "uq_categories_id_workspace",
        "categories",
        ["id", "workspace_id"],
    )
    op.create_foreign_key(
        "fk_transactions_category_workspace",
        "transactions", "categories",
        ["category_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="RESTRICT",
    )

    op.create_unique_constraint(
        "uq_category_workspace_name",
        "categories",
        ["workspace_id", "name"],
    )
    op.create_index(
        "ix_categories_workspace_id", "categories", ["workspace_id"]
    )
    op.create_index(
        "ix_transactions_workspace_id", "transactions", ["workspace_id"]
    )


def downgrade():
    bind = op.get_bind()

    # Refuse rollback if shared workspace data cannot safely fit the old schema.
    non_personal = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM workspaces "
            "WHERE workspace_type <> 'personal'"
        )
    ).scalar_one()

    invitation_count = bind.execute(
        sa.text("SELECT COUNT(*) FROM workspace_invitations")
    ).scalar_one()

    invalid_memberships = bind.execute(
        sa.text(
            """
            SELECT COUNT(*) FROM workspaces w
            WHERE (
                SELECT COUNT(*) FROM workspace_memberships m
                WHERE m.workspace_id = w.id
                  AND m.user_id = w.created_by_user_id
                  AND m.role = 'owner'
            ) <> 1
            OR (
                SELECT COUNT(*) FROM workspace_memberships m
                WHERE m.workspace_id = w.id
            ) <> 1
            """
        )
    ).scalar_one()

    duplicate_categories = bind.execute(
        sa.text(
            """
            SELECT COUNT(*) FROM (
                SELECT created_by_user_id, name
                FROM categories
                GROUP BY created_by_user_id, name
                HAVING COUNT(*) > 1
            ) AS duplicates
            """
        )
    ).scalar_one()

    if non_personal or invitation_count or invalid_memberships or duplicate_categories:
        raise RuntimeError(
            "Downgrade refused: workspace data cannot safely be represented "
            "by the original user-based schema."
        )

    # Restore the old user ownership columns.
    op.add_column(
        "categories", sa.Column("user_id", sa.Uuid(), nullable=True)
    )
    op.add_column(
        "transactions", sa.Column("user_id", sa.Uuid(), nullable=True)
    )

    bind.execute(
        sa.text("UPDATE categories SET user_id = created_by_user_id")
    )
    bind.execute(
        sa.text("UPDATE transactions SET user_id = created_by_user_id")
    )

    op.drop_constraint(
        "fk_transactions_category_workspace",
        "transactions",
        type_="foreignkey",
    )
    op.drop_constraint(
        "uq_categories_id_workspace",
        "categories",
        type_="unique",
    )
    op.drop_constraint(
        "uq_category_workspace_name",
        "categories",
        type_="unique",
    )

    op.drop_index("ix_categories_workspace_id", table_name="categories")
    op.drop_index("ix_transactions_workspace_id", table_name="transactions")

    for name, table in (
        ("transactions_workspace_id_fkey", "transactions"),
        ("transactions_created_by_user_id_fkey", "transactions"),
        ("categories_workspace_id_fkey", "categories"),
        ("categories_created_by_user_id_fkey", "categories"),
    ):
        op.drop_constraint(name, table, type_="foreignkey")

    op.drop_column("transactions", "workspace_id")
    op.drop_column("transactions", "created_by_user_id")
    op.drop_column("categories", "workspace_id")
    op.drop_column("categories", "created_by_user_id")

    op.alter_column("categories", "user_id", nullable=False)
    op.alter_column("transactions", "user_id", nullable=False)

    op.create_foreign_key(
        "categories_user_id_fkey",
        "categories", "users",
        ["user_id"], ["id"],
    )
    op.create_unique_constraint(
        "categories_user_id_name_key",
        "categories",
        ["user_id", "name"],
    )
    op.create_index(
        "ix_categories_user_id", "categories", ["user_id"]
    )
    op.create_foreign_key(
        "transactions_user_id_fkey",
        "transactions", "users",
        ["user_id"], ["id"],
    )
    op.create_foreign_key(
        "transactions_category_id_fkey",
        "transactions", "categories",
        ["category_id"], ["id"],
    )
    op.create_index(
        "ix_transactions_user_id", "transactions", ["user_id"]
    )

    op.drop_table("workspace_invitations")
    op.drop_table("workspace_memberships")
    op.drop_table("workspaces")
