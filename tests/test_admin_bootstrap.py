from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.database import _bootstrap_configured_administrator


class ConfiguredAdministratorBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.email = "dev-admin@example.test"
        self.full_name = "Local Development Admin"
        self.password = "test-only-bootstrap-password"
        self.app = SimpleNamespace(
            config={
                "ENV": "production",
                "ADMIN_BOOTSTRAP_EMAIL": self.email,
                "ADMIN_BOOTSTRAP_FULL_NAME": self.full_name,
                "ADMIN_BOOTSTRAP_PASSWORD": self.password,
            }
        )

    def test_production_creates_superadmin_from_configured_values(self):
        database = SimpleNamespace(session=Mock())
        database.session.scalar.return_value = None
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
        self.assertIn("Created configured SuperAdmin account.", output.getvalue())
        self.assertNotIn(self.email, output.getvalue())
        self.assertNotIn(self.password, output.getvalue())

    def test_existing_active_superadmin_is_not_modified(self):
        administrator = SimpleNamespace(role="superadmin", is_active=True)
        database = SimpleNamespace(session=Mock())
        database.session.scalar.return_value = administrator
        output = StringIO()

        with (
            patch("app.database.db", database),
            patch("app.auth.services.provision_administrator") as provision,
            redirect_stdout(output),
        ):
            _bootstrap_configured_administrator(self.app)

        provision.assert_not_called()
        self.assertIn("Configured SuperAdmin account is ready.", output.getvalue())

    def test_partial_configuration_fails_closed_without_database_access(self):
        self.app.config["ADMIN_BOOTSTRAP_FULL_NAME"] = None
        database = SimpleNamespace(session=Mock())

        with (
            patch("app.database.db", database),
            patch("app.auth.services.provision_administrator") as provision,
            self.assertRaisesRegex(RuntimeError, "requires all three"),
        ):
            _bootstrap_configured_administrator(self.app)

        database.session.scalar.assert_not_called()
        provision.assert_not_called()

    def test_existing_inactive_or_non_superadmin_account_fails_closed(self):
        for administrator in (
            SimpleNamespace(role="admin", is_active=True),
            SimpleNamespace(role="superadmin", is_active=False),
        ):
            with self.subTest(role=administrator.role, active=administrator.is_active):
                database = SimpleNamespace(session=Mock())
                database.session.scalar.return_value = administrator

                with (
                    patch("app.database.db", database),
                    patch("app.auth.services.provision_administrator") as provision,
                    self.assertRaisesRegex(RuntimeError, "inactive account"),
                ):
                    _bootstrap_configured_administrator(self.app)

                provision.assert_not_called()

    def test_bootstrap_is_skipped_without_values_or_outside_supported_environments(self):
        database = SimpleNamespace(session=Mock())
        output = StringIO()

        with patch("app.database.db", database), redirect_stdout(output):
            _bootstrap_configured_administrator(
                SimpleNamespace(config={"ENV": "production"})
            )
            test_app = SimpleNamespace(config=dict(self.app.config, ENV="testing"))
            _bootstrap_configured_administrator(test_app)

        database.session.scalar.assert_not_called()
        self.assertIn(
            "SuperAdmin bootstrap is not configured; skipping.",
            output.getvalue(),
        )


if __name__ == "__main__":
    unittest.main()
