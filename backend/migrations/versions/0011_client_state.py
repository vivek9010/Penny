from alembic import op
import sqlalchemy as sa
revision='0011'
down_revision='0010'
branch_labels=None
depends_on=None
def upgrade():
    op.create_table('client_state',sa.Column('user_id',sa.Uuid(),sa.ForeignKey('users.id',ondelete='CASCADE'),primary_key=True),sa.Column('scope',sa.String(200),primary_key=True),sa.Column('payload',sa.Text(),nullable=False))
def downgrade():
    op.drop_table('client_state')
