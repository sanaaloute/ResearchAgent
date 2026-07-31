"""rename plan tiers to basic/standard/professional

Revision ID: a9f1c3e57b24
Revises: e6a39c4d71b2
Create Date: 2026-07-30 16:15:00.000000

Renames the subscription tier system: ``free``/``pro``/``enterprise`` become
``basic``/``standard``/``professional`` (plan names Free/Pro/Enterprise become
Basic/Standard/Professional). Changes the ``plans.max_llm_tier`` server
default, remaps existing tier values and renames the seeded plan rows
(matched case-insensitively; only rows that exist are touched).
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a9f1c3e57b24'
down_revision: str | None = 'e6a39c4d71b2'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        'plans',
        'max_llm_tier',
        existing_type=sa.String(length=20),
        server_default='basic',
        existing_nullable=False,
    )
    op.execute(
        """
        UPDATE plans SET max_llm_tier = CASE max_llm_tier
            WHEN 'free' THEN 'basic'
            WHEN 'pro' THEN 'standard'
            WHEN 'enterprise' THEN 'professional'
            ELSE max_llm_tier END
        """
    )
    op.execute("UPDATE plans SET name = 'Basic' WHERE lower(name) = 'free'")
    op.execute("UPDATE plans SET name = 'Standard' WHERE lower(name) = 'pro'")
    op.execute("UPDATE plans SET name = 'Professional' WHERE lower(name) = 'enterprise'")


def downgrade() -> None:
    op.execute("UPDATE plans SET name = 'Free' WHERE lower(name) = 'basic'")
    op.execute("UPDATE plans SET name = 'Pro' WHERE lower(name) = 'standard'")
    op.execute("UPDATE plans SET name = 'Enterprise' WHERE lower(name) = 'professional'")
    op.execute(
        """
        UPDATE plans SET max_llm_tier = CASE max_llm_tier
            WHEN 'basic' THEN 'free'
            WHEN 'standard' THEN 'pro'
            WHEN 'professional' THEN 'enterprise'
            ELSE max_llm_tier END
        """
    )
    op.alter_column(
        'plans',
        'max_llm_tier',
        existing_type=sa.String(length=20),
        server_default='free',
        existing_nullable=False,
    )
