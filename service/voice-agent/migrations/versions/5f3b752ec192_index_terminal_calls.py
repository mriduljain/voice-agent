"""Index terminal-call scans used for summary recovery.

Revision ID: 5f3b752ec192
Revises: 64070b99a277
"""
from alembic import op

revision = '5f3b752ec192'
down_revision = '64070b99a277'
branch_labels = None
depends_on = None


def upgrade():
    op.create_index('ix_call_records_status_completed_at', 'call_records', ['status', 'completed_at'])


def downgrade():
    op.drop_index('ix_call_records_status_completed_at', table_name='call_records')
