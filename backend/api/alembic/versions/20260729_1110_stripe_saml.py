"""stripe billing fields + saml_configs

Revision ID: 8f3a1c2b9d04
Revises: 67499017f73a
Create Date: 2026-07-29 11:10:00.000000

Adds Stripe linkage columns (``organizations.stripe_customer_id``,
``plans.stripe_price_id``, ``subscriptions.stripe_subscription_id``) and the
per-organization SAML SSO configuration table.
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8f3a1c2b9d04'
down_revision: str | None = '67499017f73a'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'organizations',
        sa.Column('stripe_customer_id', sa.String(length=255), nullable=True),
    )
    op.create_index(
        op.f('ix_organizations_stripe_customer_id'),
        'organizations',
        ['stripe_customer_id'],
        unique=False,
    )
    op.add_column(
        'plans', sa.Column('stripe_price_id', sa.String(length=255), nullable=True)
    )
    op.add_column(
        'subscriptions',
        sa.Column('stripe_subscription_id', sa.String(length=255), nullable=True),
    )
    op.create_index(
        op.f('ix_subscriptions_stripe_subscription_id'),
        'subscriptions',
        ['stripe_subscription_id'],
        unique=False,
    )
    op.create_table(
        'saml_configs',
        sa.Column('org_id', sa.String(length=36), nullable=False),
        sa.Column('idp_entity_id', sa.String(length=1024), nullable=False),
        sa.Column('idp_sso_url', sa.String(length=2048), nullable=False),
        sa.Column('idp_slo_url', sa.String(length=2048), nullable=True),
        sa.Column('idp_x509_cert', sa.Text(), nullable=False),
        sa.Column('sp_entity_id', sa.String(length=1024), nullable=False),
        sa.Column('sp_acs_url', sa.String(length=2048), nullable=False),
        sa.Column('default_role', sa.String(length=20), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['org_id'],
            ['organizations.id'],
            name=op.f('fk_saml_configs_org_id_organizations'),
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_saml_configs')),
        sa.UniqueConstraint('org_id', name=op.f('uq_saml_configs_org_id')),
    )


def downgrade() -> None:
    op.drop_table('saml_configs')
    op.drop_index(
        op.f('ix_subscriptions_stripe_subscription_id'), table_name='subscriptions'
    )
    op.drop_column('subscriptions', 'stripe_subscription_id')
    op.drop_column('plans', 'stripe_price_id')
    op.drop_index(
        op.f('ix_organizations_stripe_customer_id'), table_name='organizations'
    )
    op.drop_column('organizations', 'stripe_customer_id')
