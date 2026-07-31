"""document folders and selection-scoped research/chat

Revision ID: e6a39c4d71b2
Revises: b4d21e7c9a05
Create Date: 2026-07-30 16:00:00.000000

Adds the ``folders`` table (self-nested document folders per workspace),
``documents.folder_id`` (NULL = workspace root; ON DELETE SET NULL so a
folder delete never cascades onto documents), ``research_runs.document_selection``
(selection snapshot for selection-scoped runs) and
``conversations.document_ids`` (retrieval scope for chat).
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e6a39c4d71b2'
down_revision: str | None = 'b4d21e7c9a05'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'folders',
        sa.Column('workspace_id', sa.String(length=36), nullable=False),
        sa.Column('parent_id', sa.String(length=36), nullable=True),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['parent_id'], ['folders.id'],
            name=op.f('fk_folders_parent_id_folders'), ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['workspace_id'], ['workspaces.id'],
            name=op.f('fk_folders_workspace_id_workspaces'), ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_folders')),
        sa.UniqueConstraint(
            'workspace_id', 'parent_id', 'name',
            name=op.f('uq_folders_workspace_id'),
        ),
    )
    op.create_index(
        op.f('ix_folders_workspace_id'), 'folders', ['workspace_id'], unique=False
    )
    op.add_column(
        'documents',
        sa.Column(
            'folder_id',
            sa.String(length=36),
            sa.ForeignKey(
                'folders.id',
                name=op.f('fk_documents_folder_id_folders'),
                ondelete='SET NULL',
            ),
            nullable=True,
        ),
    )
    op.create_index(
        op.f('ix_documents_folder_id'), 'documents', ['folder_id'], unique=False
    )
    op.add_column(
        'research_runs',
        sa.Column('document_selection', sa.JSON(), nullable=True),
    )
    op.add_column(
        'conversations',
        sa.Column('document_ids', sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('conversations', 'document_ids')
    op.drop_column('research_runs', 'document_selection')
    op.drop_index(op.f('ix_documents_folder_id'), table_name='documents')
    op.drop_column('documents', 'folder_id')
    op.drop_index(op.f('ix_folders_workspace_id'), table_name='folders')
    op.drop_table('folders')
