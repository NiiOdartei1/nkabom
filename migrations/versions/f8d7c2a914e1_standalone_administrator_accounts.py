"""Move administrators into a standalone account table.

Revision ID: f8d7c2a914e1
Revises: ec2a4b80b464
"""
import secrets

from alembic import op
from argon2 import PasswordHasher
import sqlalchemy as sa


revision = "f8d7c2a914e1"
down_revision = "ec2a4b80b464"
branch_labels = None
depends_on = None


def _add_administrator_actor(table_name):
    with op.batch_alter_table(table_name) as batch_op:
        batch_op.add_column(
            sa.Column("administrator_id", sa.Integer(), nullable=True)
        )
        batch_op.create_foreign_key(
            f"fk_{table_name}_administrator_id_administrators",
            "administrators",
            ["administrator_id"],
            ["id"],
            ondelete="SET NULL",
        )


def _replace_foreign_key(table_name, column_name, old_table, new_table, ondelete):
    if op.get_bind().dialect.name == "sqlite":
        naming_convention = {
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"
        }
        old_name = f"fk_{table_name}_{column_name}_{old_table}"
        with op.batch_alter_table(
            table_name,
            naming_convention=naming_convention,
        ) as batch_op:
            batch_op.drop_constraint(old_name, type_="foreignkey")
            batch_op.create_foreign_key(
                f"fk_{table_name}_{column_name}_{new_table}",
                new_table,
                [column_name],
                ["id"],
                ondelete=ondelete,
            )
        return

    with op.batch_alter_table(table_name) as batch_op:
        batch_op.drop_constraint(
            f"{table_name}_{column_name}_fkey",
            type_="foreignkey",
        )
        batch_op.create_foreign_key(
            f"fk_{table_name}_{column_name}_{new_table}",
            new_table,
            [column_name],
            ["id"],
            ondelete=ondelete,
        )


def upgrade():
    op.create_table(
        "administrators_new",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column(
            "account_active",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.Column("suspended_at", sa.DateTime(timezone=True)),
        sa.Column("role", sa.String(length=16), server_default="admin", nullable=False),
        sa.Column("auth_version", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('admin', 'superadmin')",
            name="ck_administrators_role",
        ),
        sa.UniqueConstraint("email", name="uq_administrators_email"),
    )
    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO administrators_new
                (id, email, full_name, password_hash, account_active,
                 suspended_at, role, auth_version, created_at, updated_at)
            SELECT users.id, users.email, users.full_name, users.password_hash,
                   users.account_active, users.suspended_at,
                   CASE
                       WHEN administrators.role = 'superadmin'
                            OR users.is_super_admin = true
                       THEN 'superadmin'
                       ELSE 'admin'
                   END,
                   users.auth_version,
                   COALESCE(administrators.created_at, users.created_at),
                   users.updated_at
            FROM users
            LEFT JOIN administrators ON administrators.user_id = users.id
            WHERE users.is_admin = true
               OR users.is_super_admin = true
               OR administrators.user_id IS NOT NULL
            """
        )
    )
    op.drop_table("administrators")
    op.rename_table("administrators_new", "administrators")

    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            sa.text(
                "SELECT setval(pg_get_serial_sequence('administrators', 'id'), "
                "COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM administrators"
            )
        )

    _add_administrator_actor("auth_audit_events")
    _add_administrator_actor("activity_audit_events")
    _add_administrator_actor("notifications")

    op.execute(
        sa.text(
            "UPDATE auth_audit_events SET administrator_id = user_id "
            "WHERE user_id IN (SELECT id FROM administrators)"
        )
    )
    op.execute(
        sa.text(
            "UPDATE auth_audit_events SET user_id = NULL "
            "WHERE administrator_id IS NOT NULL"
        )
    )
    op.execute(
        sa.text(
            "UPDATE activity_audit_events SET administrator_id = actor_id "
            "WHERE actor_id IN (SELECT id FROM administrators)"
        )
    )
    op.execute(
        sa.text(
            "UPDATE activity_audit_events SET actor_id = NULL "
            "WHERE administrator_id IS NOT NULL"
        )
    )
    op.execute(
        sa.text(
            "UPDATE notifications SET administrator_id = actor_id "
            "WHERE actor_id IN (SELECT id FROM administrators)"
        )
    )
    op.execute(
        sa.text(
            "UPDATE notifications SET actor_id = NULL "
            "WHERE administrator_id IS NOT NULL"
        )
    )

    op.execute(
        sa.text(
            "UPDATE content_reports SET reviewer_id = NULL "
            "WHERE reviewer_id IS NOT NULL "
            "AND reviewer_id NOT IN (SELECT id FROM administrators)"
        )
    )
    op.execute(
        sa.text(
            "UPDATE email_infrastructure_settings SET updated_by_id = NULL "
            "WHERE updated_by_id IS NOT NULL "
            "AND updated_by_id NOT IN (SELECT id FROM administrators)"
        )
    )
    invalid_moderation_actors = op.get_bind().execute(
        sa.text(
            "SELECT COUNT(*) FROM feed_moderation_actions "
            "WHERE administrator_id NOT IN (SELECT id FROM administrators)"
        )
    ).scalar_one()
    if invalid_moderation_actors:
        raise RuntimeError(
            "Cannot migrate moderation history: an action references an account "
            "that is not present in the legacy administrator registry."
        )

    _replace_foreign_key(
        "content_reports",
        "reviewer_id",
        "users",
        "administrators",
        "SET NULL",
    )
    _replace_foreign_key(
        "feed_moderation_actions",
        "administrator_id",
        "users",
        "administrators",
        "RESTRICT",
    )
    _replace_foreign_key(
        "email_infrastructure_settings",
        "updated_by_id",
        "users",
        "administrators",
        "SET NULL",
    )

    if op.get_bind().execute(
        sa.text("SELECT 1 FROM administrators LIMIT 1")
    ).first():
        disabled_password_hash = PasswordHasher().hash(secrets.token_urlsafe(48))
        op.get_bind().execute(
            sa.text(
                """
                UPDATE users
                SET email = 'legacy-admin-' || CAST(id AS VARCHAR) || '@invalid.nkabom',
                    full_name = 'Former administrator',
                    password_hash = :disabled_password_hash,
                    account_active = false,
                    email_verified_at = NULL,
                    auth_version = auth_version + 1
                WHERE id IN (SELECT id FROM administrators)
                """
            ),
            {"disabled_password_hash": disabled_password_hash},
        )
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("is_admin")
        batch_op.drop_column("is_super_admin")


def downgrade():
    raise RuntimeError(
        "Standalone administrator accounts cannot be merged back into user "
        "accounts without changing their identity and authorization model."
    )
