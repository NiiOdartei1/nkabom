from concurrent.futures import ThreadPoolExecutor
import re
import unittest

from sqlalchemy import func, inspect, select

from app.database import initialize_database
from app.extensions import db
from app.models.identity import Administrator, User
from tests.postgres_test_support import create_test_app, drop_test_schema


class ProductionDatabaseInitializationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_test_app({
            "SECRET_KEY": "database-initialization-test-key",
            "NKABOM_BOOTSTRAP_ADMIN_EMAIL": "initial-admin@example.test",
            "NKABOM_BOOTSTRAP_ADMIN_NAME": "Initial SuperAdmin",
            "NKABOM_BOOTSTRAP_ADMIN_PASSWORD": "test-only-bootstrap-password",
        })
        self.app.config["ENV"] = "production"
        self.context = self.app.app_context()
        self.context.push()
        drop_test_schema()
        self.runner = self.app.test_cli_runner()

    def tearDown(self):
        drop_test_schema()
        self.context.pop()

    def test_init_command_applies_migrations_and_creates_missing_model_tables(self):
        first_run = self.runner.invoke(args=["db-init"])

        self.assertEqual(0, first_run.exit_code, first_run.output)
        self.assertIn("Database dialect: postgresql", first_run.output)
        self.assertIn("PostgreSQL connection: connected", first_run.output)
        self.assertIn("PostgreSQL schema initialization lock: acquired", first_run.output)
        self.assertIn("Schema verification: PASS", first_run.output)
        if db.engine.url.password:
            self.assertNotIn(db.engine.url.password, first_run.output)
        with self.app.app_context():
            tables = set(inspect(db.engine).get_table_names())
            self.assertIn("users", tables)
            self.assertIn("open_to_work_preferences", tables)
            self.assertIn("open_to_work_items", tables)
            self.assertIn("user_dashboard_preferences", tables)
            user = User(
                email="migration-preservation@example.test",
                full_name="Migration Preservation",
                password_hash="not-used-by-tests",
                account_active=True,
            )
            db.session.add(user)
            db.session.commit()
            user_id = user.id

        second_run = self.runner.invoke(args=["db-init"])
        self.assertEqual(0, second_run.exit_code, second_run.output)
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(User, user_id))
            self.assertEqual(
                db.engine.dialect.name,
                "postgresql",
            )
            self.assertIn("Current Alembic revision: d2fe5f4473c1", second_run.output)

    def test_concurrent_initialization_calls_are_serialized(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    lambda _: initialize_database(self.app),
                    range(2),
                )
            )

        self.assertTrue(all(report["initialized"] for report in results))
        self.assertEqual(1, len({report["current_revision"] for report in results}))
        with self.app.app_context():
            self.assertEqual(
                1,
                db.session.scalar(
                    select(func.count(Administrator.id)).where(
                        Administrator.role == "superadmin"
                    )
                ),
            )

    def test_bootstrapped_superadmin_can_log_in_and_access_dashboard(self):
        email = "login-bootstrap@example.test"
        password = "valid-test-password"
        self.app.config.update(
            NKABOM_BOOTSTRAP_ADMIN_EMAIL=email,
            NKABOM_BOOTSTRAP_ADMIN_NAME="Login SuperAdmin",
            NKABOM_BOOTSTRAP_ADMIN_PASSWORD=password,
        )
        result = self.runner.invoke(args=["db-init"])
        self.assertEqual(0, result.exit_code, result.output)

        client = self.app.test_client()
        login_page = client.get("/admin/login")
        self.assertEqual(200, login_page.status_code)
        token = re.search(
            rb'name="csrf_token" type="hidden" value="([^"]+)"',
            login_page.data,
        )
        self.assertIsNotNone(token)

        login_response = client.post(
            "/admin/login",
            data={
                "csrf_token": token.group(1).decode(),
                "email": email,
                "password": password,
                "remember": "",
                "submit": "Sign in",
            },
        )
        self.assertEqual(302, login_response.status_code)
        self.assertIn("/admin/dashboard", login_response.headers["Location"])
        dashboard_response = client.get("/admin/dashboard")
        self.assertEqual(200, dashboard_response.status_code)

        failed_client = self.app.test_client()
        failed_login_page = failed_client.get("/admin/login")
        failed_token = re.search(
            rb'name="csrf_token" type="hidden" value="([^"]+)"',
            failed_login_page.data,
        )
        failed_response = failed_client.post(
            "/admin/login",
            data={
                "csrf_token": failed_token.group(1).decode(),
                "email": email,
                "password": "incorrect-test-password",
                "remember": "",
                "submit": "Sign in",
            },
        )
        self.assertEqual(200, failed_response.status_code)
        self.assertIn(
            b"Administrator credentials were not accepted.",
            failed_response.data,
        )

    def test_production_init_bootstraps_configured_superadmin_idempotently(self):
        email = "railway-bootstrap@example.test"
        password = "test-only-bootstrap-password"
        self.app.config.update(
            NKABOM_BOOTSTRAP_ADMIN_EMAIL=email,
            NKABOM_BOOTSTRAP_ADMIN_NAME="Railway Bootstrap",
            NKABOM_BOOTSTRAP_ADMIN_PASSWORD=password,
        )

        first_run = self.runner.invoke(args=["db-init"])

        self.assertEqual(0, first_run.exit_code, first_run.output)
        self.assertIn(
            "Created and verified the configured SuperAdmin account.",
            first_run.output,
        )
        self.assertNotIn(password, first_run.output)
        with self.app.app_context():
            administrator = db.session.scalar(
                select(Administrator).where(Administrator.email == email)
            )
            self.assertIsNotNone(administrator)
            self.assertTrue(administrator.is_active)
            self.assertEqual("superadmin", administrator.role)
            self.assertTrue(administrator.password_hash.startswith("$argon2id$"))
            administrator_id = administrator.id

        second_run = self.runner.invoke(args=["db-init"])

        self.assertEqual(0, second_run.exit_code, second_run.output)
        self.assertIn(
            "An active SuperAdmin already exists; bootstrap is unchanged.",
            second_run.output,
        )
        with self.app.app_context():
            administrators = db.session.scalars(
                select(Administrator).where(Administrator.email == email)
            ).all()
            self.assertEqual([administrator_id], [item.id for item in administrators])

    def test_partial_production_bootstrap_configuration_fails_closed(self):
        self.app.config.update(
            NKABOM_BOOTSTRAP_ADMIN_EMAIL="incomplete@example.test",
            NKABOM_BOOTSTRAP_ADMIN_NAME=None,
            NKABOM_BOOTSTRAP_ADMIN_PASSWORD=None,
        )

        result = self.runner.invoke(args=["db-init"])

        self.assertNotEqual(0, result.exit_code)
        self.assertIn(
            "requires all three NKABOM_BOOTSTRAP_ADMIN_* settings",
            result.output,
        )
        with self.app.app_context():
            self.assertIsNone(
                db.session.scalar(
                    select(Administrator).where(
                        Administrator.email == "incomplete@example.test"
                    )
                )
            )

    def test_production_init_fails_without_credentials_when_no_superadmin_exists(self):
        self.app.config.update(
            NKABOM_BOOTSTRAP_ADMIN_EMAIL=None,
            NKABOM_BOOTSTRAP_ADMIN_NAME=None,
            NKABOM_BOOTSTRAP_ADMIN_PASSWORD=None,
        )

        result = self.runner.invoke(args=["db-init"])

        self.assertNotEqual(0, result.exit_code)
        self.assertIn("No active SuperAdmin exists", result.output)
        self.assertIn("NKABOM_BOOTSTRAP_ADMIN_PASSWORD", result.output)

    def test_existing_superadmin_password_is_preserved(self):
        email = "preserved-admin@example.test"
        original_password = "original-test-password"
        self.app.config.update(
            NKABOM_BOOTSTRAP_ADMIN_EMAIL=email,
            NKABOM_BOOTSTRAP_ADMIN_NAME="Preserved SuperAdmin",
            NKABOM_BOOTSTRAP_ADMIN_PASSWORD=original_password,
        )
        first_run = self.runner.invoke(args=["db-init"])
        self.assertEqual(0, first_run.exit_code, first_run.output)

        self.app.config["NKABOM_BOOTSTRAP_ADMIN_PASSWORD"] = "different-test-password"
        second_run = self.runner.invoke(args=["db-init"])
        self.assertEqual(0, second_run.exit_code, second_run.output)

        with self.app.app_context():
            from app.auth.services import AuthError, authenticate_administrator

            self.assertEqual(
                email,
                authenticate_administrator(email, original_password).email,
            )
            with self.assertRaises(AuthError):
                authenticate_administrator(email, "different-test-password")

    def test_existing_non_superadmin_is_never_promoted(self):
        administrator = Administrator(
            email="existing-admin@example.test",
            full_name="Existing Admin",
            password_hash="unused-test-hash",
            account_active=True,
            role="admin",
        )
        db.session.add(administrator)
        db.session.commit()
        self.app.config.update(
            NKABOM_BOOTSTRAP_ADMIN_EMAIL="new-superadmin@example.test",
            NKABOM_BOOTSTRAP_ADMIN_NAME="New SuperAdmin",
            NKABOM_BOOTSTRAP_ADMIN_PASSWORD="test-only-bootstrap-password",
        )

        result = self.runner.invoke(args=["db-init"])

        self.assertNotEqual(0, result.exit_code)
        self.assertIn("no active SuperAdmin", result.output)
        with self.app.app_context():
            self.assertEqual("admin", db.session.get(Administrator, administrator.id).role)
            self.assertIsNone(
                db.session.scalar(
                    select(Administrator).where(
                        Administrator.email == "new-superadmin@example.test"
                    )
                )
            )


if __name__ == "__main__":
    unittest.main()
