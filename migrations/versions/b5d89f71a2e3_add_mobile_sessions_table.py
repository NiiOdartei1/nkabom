"""Add mobile_sessions table for native mobile authentication

Revision ID: b5d89f71a2e3
Revises: ed40704d162c
Create Date: 2026-12-28 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b5d89f71a2e3'
down_revision = 'ed40704d162c'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'mobile_sessions',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('family_id', sa.String(length=64), nullable=False),
        sa.Column('device_name', sa.String(length=120), server_default='Mobile Device', nullable=False),
        sa.Column('device_platform', sa.String(length=32), server_default='android', nullable=False),
        sa.Column('device_id', sa.String(length=120), nullable=True),
        sa.Column('access_token_hash', sa.String(length=64), nullable=False),
        sa.Column('refresh_token_hash', sa.String(length=64), nullable=False),
        sa.Column('access_expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('refresh_expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('auth_version', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.Column('last_used_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revocation_reason', sa.String(length=64), nullable=True),
        sa.Column('replaced_by_session_id', sa.String(length=36), nullable=True),
        sa.Column('ip_address', sa.String(length=45), nullable=True),
        sa.Column('user_agent', sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('access_token_hash', name='uq_mobile_sessions_access_token_hash'),
        sa.UniqueConstraint('refresh_token_hash', name='uq_mobile_sessions_refresh_token_hash')
    )
    with op.batch_alter_table('mobile_sessions', schema=None) as batch_op:
        batch_op.create_index('ix_mobile_sessions_user_id', ['user_id'], unique=False)
        batch_op.create_index('ix_mobile_sessions_access_token_hash', ['access_token_hash'], unique=False)
        batch_op.create_index('ix_mobile_sessions_refresh_token_hash', ['refresh_token_hash'], unique=False)
        batch_op.create_index('ix_mobile_sessions_access_expires_at', ['access_expires_at'], unique=False)
        batch_op.create_index('ix_mobile_sessions_refresh_expires_at', ['refresh_expires_at'], unique=False)
        batch_op.create_index('ix_mobile_sessions_user_created', ['user_id', 'created_at'], unique=False)
        batch_op.create_index('ix_mobile_sessions_family_id', ['family_id'], unique=False)


def downgrade():
    with op.batch_alter_table('mobile_sessions', schema=None) as batch_op:
        batch_op.drop_index('ix_mobile_sessions_family_id')
        batch_op.drop_index('ix_mobile_sessions_user_created')
        batch_op.drop_index('ix_mobile_sessions_refresh_expires_at')
        batch_op.drop_index('ix_mobile_sessions_access_expires_at')
        batch_op.drop_index('ix_mobile_sessions_refresh_token_hash')
        batch_op.drop_index('ix_mobile_sessions_access_token_hash')
        batch_op.drop_index('ix_mobile_sessions_user_id')

    op.drop_table('mobile_sessions')
