"""link workflow runs to tasks and record when results were reported

Revision ID: c3f8a9d1e7b2
Revises: a51c0e7d2f93
Create Date: 2026-12-06 14:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3f8a9d1e7b2'
down_revision: Union[str, Sequence[str], None] = 'a51c0e7d2f93'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('workflow_runs') as batch:
        batch.add_column(sa.Column('task_id', sa.Uuid(), nullable=True))
        batch.add_column(sa.Column('reported_at', sa.DateTime(timezone=True), nullable=True))
        batch.create_index(batch.f('ix_workflow_runs_task_id'), ['task_id'], unique=False)
        batch.create_foreign_key(
            'fk_workflow_runs_task_id_tasks', 'tasks', ['task_id'], ['id'], ondelete='SET NULL'
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('workflow_runs') as batch:
        batch.drop_constraint('fk_workflow_runs_task_id_tasks', type_='foreignkey')
        batch.drop_index(batch.f('ix_workflow_runs_task_id'))
        batch.drop_column('reported_at')
        batch.drop_column('task_id')
