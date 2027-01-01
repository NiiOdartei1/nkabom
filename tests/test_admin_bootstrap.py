from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.database import _bootstrap_configured_administrator


class ConfiguredAdministratorBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.email = "dev-admin@example.com"
        self.full_name = "Local Development Admin"
        self.password = "test-only-bootstrap-password"
        self.app = SimpleNamespace(
            config={
                "ENV": "production",
                "NKABOM_BOOTSTRAP_ADMIN_EMAIL": self.email,
                "NKABOM_BOOTSTRAP_ADMIN_NAME": self.full_name,
                "NKABOM_BOOTSTRAP_ADMIN_PASSWORD": self.password,
            }
        )

    def test_production_creates_superadmin_from_configured_values(self):
        database = SimpleNamespace(session=Mock())
        created_administrator = SimpleNamespace(
            role="superadmin",
            is_active=True,
        )
        database.session.scalar.side_effect = [
            None,
            None,
            None,
            created_administrator,
        ]
        output = StringIO()

        with (
            patch("app.database.db", database),
            patch("app.auth.services.provision_administrator") as provision,
            redirect_stdout(output),
        ):
            _bootstrap_configured_administrator(self.app)

        provision.assert_called_once_with(
            self.full_name,
            self.email,
            self.password,
            superadmin=True,
        )
        self.assertIn(
            "Created and verified the configured SuperAdmin account.",
            output.getvalue(),
        )
        self.assertNotIn(self.email, output.getvalue())
        self.assertNotIn(self.password, output.getvalue())

    def test_existing_active_superadmin_is_preserved_without_credentials(self):
        database = SimpleNamespace(session=Mock())
        database.session.scalar.return_value = 1
        output = StringIO()
        app = SimpleNamespace(config={"ENV": "production"})

        with (
            patch("app.database.db", database),
            patch("app.auth.services.provision_administrator") as provision,
            redirect_stdout(output),
        ):
            _bootstrap_configured_administrator(app)

        provision.assert_not_called()
        self.assertIn(
            "An active SuperAdmin already exists; bootstrap is unchanged.",
            output.getvalue(),
        )

    def test_missing_production_configuration_fails_when_no_admin_exists(self):
        database = SimpleNamespace(session=Mock())
        database.session.scalar.side_effect = [None, None]
        app = SimpleNamespace(config={"ENV": "production"})

        with (
            patch("app.database.db", database),
            patch("app.auth.services.provision_administrator") as provision,
            self.assertRaisesRegex(RuntimeError, "No active SuperAdmin exists"),
        ):
            _bootstrap_configured_administrator(app)

        provision.assert_not_called()

    def test_partial_configuration_fails_closed_when_no_admin_exists(self):
        self.app.config["NKABOM_BOOTSTRAP_ADMIN_NAME"] = None
        database = SimpleNamespace(session=Mock())
        database.session.scalar.side_effect = [None, None]

        with (
            patch("app.database.db", database),
            patch("app.auth.services.provision_administrator") as provision,
            self.assertRaisesRegex(RuntimeError, "requires all three"),
        ):
            _bootstrap_configured_administrator(self.app)

        provision.assert_not_called()

    def test_existing_administrator_is_not_promoted_when_no_superadmin_exists(self):
        database = SimpleNamespace(session=Mock())
        database.session.scalar.side_effect = [None, 1]

        with (
            patch("app.database.db", database),
            patch("app.auth.services.provision_administrator") as provision,
            self.assertRaisesRegex(RuntimeError, "no active SuperAdmin"),
        ):
            _bootstrap_configured_administrator(self.app)

        provision.assert_not_called()

    def test_invalid_password_configuration_fails_without_logging_password(self):
        database = SimpleNamespace(session=Mock())
        database.session.scalar.side_effect = [None, None, None]
        auth_database = SimpleNamespace(session=Mock())
        auth_database.session.scalar.return_value = None
        output = StringIO()

        with (
            patch("app.database.db", database),
            patch("app.auth.services.db", auth_database),
            redirect_stdout(output),
            self.assertRaisesRegex(RuntimeError, "Password must be between"),
        ):
            _bootstrap_configured_administrator(
                SimpleNamespace(
                    config={
                        "ENV": "production",
                        "NKABOM_BOOTSTRAP_ADMIN_EMAIL": self.email,
                        "NKABOM_BOOTSTRAP_ADMIN_NAME": self.full_name,
                        "NKABOM_BOOTSTRAP_ADMIN_PASSWORD": "too-short",
                    }
                )
            )

        self.assertNotIn("too-short", output.getvalue())

    def test_bootstrap_is_skipped_without_values_or_outside_supported_environments(self):
        database = SimpleNamespace(session=Mock())
        database.session.scalar.side_effect = [None, None]
        output = StringIO()

        with patch("app.database.db", database), redirect_stdout(output):
            _bootstrap_configured_administrator(
                SimpleNamespace(config={"ENV": "development"})
            )
            test_app = SimpleNamespace(config=dict(self.app.config, ENV="testing"))
            _bootstrap_configured_administrator(test_app)

        self.assertEqual(2, database.session.scalar.call_count)
        self.assertIn(
            "SuperAdmin bootstrap is not configured; skipping.",
            output.getvalue(),
        )


if __name__ == "__main__":
    unittest.main()
