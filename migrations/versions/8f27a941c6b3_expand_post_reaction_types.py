"""Allow all supported post reaction types.

Revision ID: 8f27a941c6b3
Revises: d2fe5f4473c1
"""
from alembic import op
from sqlalchemy import text


revision = "8f27a941c6b3"
down_revision = "d2fe5f4473c1"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint(
        "ck_feed_reaction_type",
        "feed_post_reactions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_feed_reaction_type",
        "feed_post_reactions",
        "reaction_type IN ('like', 'celebrate', 'support', 'love', 'insightful', 'funny')",
    )


def downgrade():
    has_new_reactions = op.get_bind().scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM feed_post_reactions "
            "WHERE reaction_type IN ('love', 'funny'))"
        )
    )
    if has_new_reactions:
        raise RuntimeError(
            "Cannot downgrade post reactions while Love or Funny reactions exist; "
            "preserve the data and deploy a compatible application first."
        )
    op.drop_constraint(
        "ck_feed_reaction_type",
        "feed_post_reactions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_feed_reaction_type",
        "feed_post_reactions",
        "reaction_type IN ('like', 'support', 'celebrate', 'insightful')",
    )
