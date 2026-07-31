"""plan-gated LLM catalog

Revision ID: b4d21e7c9a05
Revises: 8f3a1c2b9d04
Create Date: 2026-07-30 15:05:00.000000

Adds ``plans.max_llm_tier`` for plan-gated access to the platform-managed
LLM catalog, and drops the per-user BYO-LLM credential columns
(``users.llm_base_url``, ``users.llm_api_key_encrypted``) — credentials are
now platform-side; users keep only their provider/model selection.
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b4d21e7c9a05'
down_revision: str | None = '8f3a1c2b9d04'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'plans',
        sa.Column(
            'max_llm_tier',
            sa.String(length=20),
            server_default='free',
            nullable=False,
        ),
    )
    op.drop_column('users', 'llm_base_url')
    op.drop_column('users', 'llm_api_key_encrypted')


def downgrade() -> None:
    op.add_column(
        'users',
        sa.Column('llm_api_key_encrypted', sa.String(length=2048), nullable=True),
    )
    op.add_column(
        'users',
        sa.Column('llm_base_url', sa.String(length=1024), nullable=True),
    )
    op.drop_column('plans', 'max_llm_tier')
