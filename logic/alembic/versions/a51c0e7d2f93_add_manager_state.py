"""add manager state to chat memory

Revision ID: a51c0e7d2f93
Revises: db67819fde4b
Create Date: 2026-12-06 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a51c0e7d2f93'
down_revision: Union[str, Sequence[str], None] = 'db67819fde4b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('chat_memories') as batch:
        batch.add_column(sa.Column('manager_state', sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('chat_memories') as batch:
        batch.drop_column('manager_state')
