"""Add protected transaction PIN."""
from alembic import op
import sqlalchemy as sa
revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None
def upgrade():
    op.add_column('users', sa.Column('tpin_hash', sa.String(255), nullable=True))
    op.add_column('users', sa.Column('tpin_failures', sa.Integer(), server_default='0', nullable=False))
    op.add_column('users', sa.Column('tpin_locked_until', sa.DateTime(timezone=True), nullable=True))
def downgrade():
    for name in ['tpin_locked_until','tpin_failures','tpin_hash']:
        op.drop_column('users', name)
