"""Add persistent recommendation engine settings.

Revision ID: d2fe5f4473c1
Revises: 6cb4b8af1392, b5d89f71a2e3
"""
from alembic import op
import sqlalchemy as sa


revision = "d2fe5f4473c1"
down_revision = ("6cb4b8af1392", "b5d89f71a2e3")
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "recommendation_engine_settings",
        sa.Column("engine_key", sa.String(length=48), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("weights", sa.JSON(), nullable=True),
        sa.Column("updated_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["administrators.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("engine_key"),
    )


def downgrade():
    op.drop_table("recommendation_engine_settings")
