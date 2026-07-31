"""rename stripe billing columns to paddle

Revision ID: c4a8f2d60e17
Revises: a9f1c3e57b24
Create Date: 2026-07-30 23:30:00.000000

Switches the payment provider from Stripe to Paddle: renames
``organizations.stripe_customer_id`` -> ``paddle_customer_id``,
``plans.stripe_price_id`` -> ``paddle_price_id`` and
``subscriptions.stripe_subscription_id`` -> ``paddle_subscription_id``,
renaming the two indexes to match.
"""
from collections.abc import Sequence

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c4a8f2d60e17'
down_revision: str | None = 'a9f1c3e57b24'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index(op.f('ix_organizations_stripe_customer_id'), table_name='organizations')
    op.alter_column(
        'organizations', 'stripe_customer_id', new_column_name='paddle_customer_id'
    )
    op.create_index(
        op.f('ix_organizations_paddle_customer_id'),
        'organizations',
        ['paddle_customer_id'],
        unique=False,
    )
    op.alter_column('plans', 'stripe_price_id', new_column_name='paddle_price_id')
    op.drop_index(op.f('ix_subscriptions_stripe_subscription_id'), table_name='subscriptions')
    op.alter_column(
        'subscriptions', 'stripe_subscription_id', new_column_name='paddle_subscription_id'
    )
    op.create_index(
        op.f('ix_subscriptions_paddle_subscription_id'),
        'subscriptions',
        ['paddle_subscription_id'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_subscriptions_paddle_subscription_id'), table_name='subscriptions')
    op.alter_column(
        'subscriptions', 'paddle_subscription_id', new_column_name='stripe_subscription_id'
    )
    op.create_index(
        op.f('ix_subscriptions_stripe_subscription_id'),
        'subscriptions',
        ['stripe_subscription_id'],
        unique=False,
    )
    op.alter_column('plans', 'paddle_price_id', new_column_name='stripe_price_id')
    op.drop_index(op.f('ix_organizations_paddle_customer_id'), table_name='organizations')
    op.alter_column(
        'organizations', 'paddle_customer_id', new_column_name='stripe_customer_id'
    )
    op.create_index(
        op.f('ix_organizations_stripe_customer_id'),
        'organizations',
        ['stripe_customer_id'],
        unique=False,
    )
