import unittest
import tomllib
from pathlib import Path

from sqlalchemy import inspect

from app import create_app
from app.extensions import db


class ProductionDatabaseInitializationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "ENV": "development",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "SECRET_KEY": "database-initialization-test-key",
            "TESTING": True,
        })
        self.app.config["ENV"] = "production"
        self.runner = self.app.test_cli_runner()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_init_command_applies_migrations_and_creates_missing_model_tables(self):
        first_run = self.runner.invoke(args=["db-init"])

        self.assertEqual(0, first_run.exit_code, first_run.output)
        with self.app.app_context():
            tables = set(inspect(db.engine).get_table_names())
            self.assertIn("users", tables)
            self.assertIn("open_to_work_preferences", tables)
            self.assertIn("open_to_work_items", tables)
            self.assertIn("user_dashboard_preferences", tables)

        second_run = self.runner.invoke(args=["db-init"])
        self.assertEqual(0, second_run.exit_code, second_run.output)

    def test_railway_runs_database_initialization_before_starting_replicas(self):
        config_path = Path(__file__).resolve().parents[1] / "railway.toml"
        with config_path.open("rb") as config_file:
            config = tomllib.load(config_file)

        self.assertEqual(
            ["flask --app wsgi:app db-init"],
            config["deploy"]["preDeployCommand"],
        )


if __name__ == "__main__":
    unittest.main()
