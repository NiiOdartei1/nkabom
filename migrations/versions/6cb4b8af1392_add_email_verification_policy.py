"""Add independent email verification policy and per-user states.

Revision ID: 6cb4b8af1392
Revises: f8d7c2a914e1
"""
from alembic import op
import sqlalchemy as sa


revision = "6cb4b8af1392"
down_revision = "f8d7c2a914e1"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "email_verification_policies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "required",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("updated_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "id = 1",
            name="ck_email_verification_policy_singleton",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["administrators.id"],
            ondelete="SET NULL",
        ),
    )
    op.create_table(
        "user_email_verification_states",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column(
            "state",
            sa.String(length=16),
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "state IN ('PENDING', 'VERIFIED', 'NOT_REQUIRED')",
            name="ck_user_email_verification_state",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.execute(
        sa.text(
            """
            INSERT INTO user_email_verification_states (user_id, state)
            SELECT id,
                   CASE WHEN email_verified_at IS NOT NULL
                        THEN 'VERIFIED'
                        ELSE 'PENDING'
                   END
            FROM users
            """
        )
    )


def downgrade():
    op.drop_table("user_email_verification_states")
    op.drop_table("email_verification_policies")
