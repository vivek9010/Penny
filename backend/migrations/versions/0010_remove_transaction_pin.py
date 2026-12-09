"""Remove retired transaction PIN storage."""
from alembic import op
import sqlalchemy as sa
revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None

def upgrade():
    for name in ['tpin_locked_until', 'tpin_failures', 'tpin_hash']:
        op.drop_column('users', name)

def downgrade():
    op.add_column('users', sa.Column('tpin_hash', sa.String(255), nullable=True))
    op.add_column('users', sa.Column('tpin_failures', sa.Integer(), server_default='0', nullable=False))
    op.add_column('users', sa.Column('tpin_locked_until', sa.DateTime(timezone=True), nullable=True))
