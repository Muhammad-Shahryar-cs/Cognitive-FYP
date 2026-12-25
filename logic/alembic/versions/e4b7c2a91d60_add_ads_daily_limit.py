"""add the workspace's daily limit for ad spending

Revision ID: e4b7c2a91d60
Revises: c3f8a9d1e7b2
Create Date: 2026-12-13 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e4b7c2a91d60'
down_revision: Union[str, Sequence[str], None] = 'c3f8a9d1e7b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Plain ADD COLUMN keeps the table in place; services/ad_campaigns.py always sets both.
    op.add_column('workspaces', sa.Column('ads_daily_limit_minor', sa.Integer(), nullable=True))
    op.add_column('workspaces', sa.Column('ads_limit_currency', sa.String(length=3), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('workspaces', 'ads_limit_currency')
    op.drop_column('workspaces', 'ads_daily_limit_minor')
