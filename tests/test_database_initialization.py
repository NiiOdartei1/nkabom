from concurrent.futures import ThreadPoolExecutor
import unittest

from sqlalchemy import inspect, select

from app.database import initialize_database
from app.extensions import db
from app.models.identity import Administrator, User
from tests.postgres_test_support import create_test_app, drop_test_schema


class ProductionDatabaseInitializationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_test_app({
            "SECRET_KEY": "database-initialization-test-key",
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

    def test_production_init_bootstraps_configured_superadmin_idempotently(self):
        email = "railway-bootstrap@example.test"
        password = "test-only-bootstrap-password"
        self.app.config.update(
            ADMIN_BOOTSTRAP_EMAIL=email,
            ADMIN_BOOTSTRAP_FULL_NAME="Railway Bootstrap",
            ADMIN_BOOTSTRAP_PASSWORD=password,
        )

        first_run = self.runner.invoke(args=["db-init"])

        self.assertEqual(0, first_run.exit_code, first_run.output)
        self.assertIn("Created configured SuperAdmin account.", first_run.output)
        self.assertNotIn(password, first_run.output)
        with self.app.app_context():
            administrator = db.session.scalar(
                select(Administrator).where(Administrator.email == email)
            )
            self.assertIsNotNone(administrator)
            self.assertTrue(administrator.is_active)
            self.assertEqual("superadmin", administrator.role)
            administrator_id = administrator.id

        second_run = self.runner.invoke(args=["db-init"])

        self.assertEqual(0, second_run.exit_code, second_run.output)
        self.assertIn("Configured SuperAdmin account is ready.", second_run.output)
        with self.app.app_context():
            administrators = db.session.scalars(
                select(Administrator).where(Administrator.email == email)
            ).all()
            self.assertEqual([administrator_id], [item.id for item in administrators])

    def test_partial_production_bootstrap_configuration_fails_closed(self):
        self.app.config["ADMIN_BOOTSTRAP_EMAIL"] = "incomplete@example.test"

        result = self.runner.invoke(args=["db-init"])

        self.assertNotEqual(0, result.exit_code)
        self.assertIn("requires all three ADMIN_BOOTSTRAP_* settings", result.output)
        with self.app.app_context():
            self.assertIsNone(
                db.session.scalar(
                    select(Administrator).where(
                        Administrator.email == "incomplete@example.test"
                    )
                )
            )


if __name__ == "__main__":
    unittest.main()
