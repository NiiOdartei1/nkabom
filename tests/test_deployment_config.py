import os
from pathlib import Path
import tomllib
import unittest
from unittest.mock import patch

from app import create_app
from app.config import get_public_base_url, normalize_database_uri
from tests.postgres_test_support import create_test_app, test_database_uri


class DeploymentConfigurationTests(unittest.TestCase):
    def test_railway_public_domain_is_converted_to_https_url(self):
        with patch.dict(
            os.environ,
            {"RAILWAY_PUBLIC_DOMAIN": "nkabom-production.up.railway.app"},
            clear=True,
        ):
            self.assertEqual(
                "https://nkabom-production.up.railway.app",
                get_public_base_url(),
            )

    def test_https_signup_page_allows_same_origin_csrf_referrer(self):
        app = create_test_app(
            {
                "SECRET_KEY": "test-key-not-for-production",
            }
        )

        response = app.test_client().get(
            "/register",
            base_url="https://nkabom.example.test",
        )

        self.assertEqual(200, response.status_code)
        self.assertIn(b'<meta name="referrer" content="same-origin">', response.data)
        self.assertIn(b'name="csrf_token" type="hidden"', response.data)

    def test_postgres_database_urls_support_psycopg_and_tls_query_parameters(self):
        native = "postgresql://user:password@host:5432/nkabom?sslmode=require"
        legacy = "postgres://user:password@host:5432/nkabom?sslmode=require"

        native_normalized = normalize_database_uri(native)
        legacy_normalized = normalize_database_uri(legacy)

        self.assertTrue(native_normalized.startswith("postgresql+psycopg://"))
        self.assertIn("sslmode=require", native_normalized)
        self.assertTrue(legacy_normalized.startswith("postgresql+psycopg://"))
        self.assertIn("sslmode=require", legacy_normalized)

        app = create_app(
            {
                "ENV": "production",
                "SQLALCHEMY_DATABASE_URI": native,
                "SECRET_KEY": "a-production-secret-that-is-at-least-32-characters",
                "PUBLIC_BASE_URL": "https://staging.example.com",
            }
        )
        self.assertTrue(
            app.config["SQLALCHEMY_DATABASE_URI"].startswith(
                "postgresql+psycopg://"
            )
        )

    def test_test_database_must_be_explicit_and_separate(self):
        with patch.dict(os.environ, {"TEST_DATABASE_URL": ""}):
            with self.assertRaisesRegex(RuntimeError, "never use DATABASE_URL as a fallback"):
                test_database_uri()

        with patch.dict(
            os.environ,
            {
                "TEST_DATABASE_URL": (
                    "postgresql+psycopg://user:pass@db.example.com:5432/nkabom_test"
                ),
                "DATABASE_URL": (
                    "postgresql+psycopg://user:pass@db.example.com:5432/nkabom"
                ),
            },
        ):
            with self.assertRaisesRegex(RuntimeError, "application database server"):
                test_database_uri()

    def test_production_config_rejects_sqlite_and_short_secret(self):
        with self.assertRaisesRegex(RuntimeError, "PostgreSQL"):
            create_app(
                {
                    "ENV": "production",
                    "SQLALCHEMY_DATABASE_URI": "sqlite://",
                    "SECRET_KEY": "short",
                    "PUBLIC_BASE_URL": "https://staging.example.com",
                }
            )

        with self.assertRaisesRegex(RuntimeError, "PostgreSQL"):
            create_app(
                {
                    "ENV": "development",
                    "SQLALCHEMY_DATABASE_URI": "sqlite://",
                    "SECRET_KEY": "test-key-not-for-production",
                }
            )

        with self.assertRaisesRegex(RuntimeError, "DATABASE_URL is required"):
            create_app(
                {
                    "ENV": "development",
                    "SQLALCHEMY_DATABASE_URI": None,
                    "SECRET_KEY": "test-key-not-for-production",
                }
            )

        with self.assertRaisesRegex(RuntimeError, "strong production"):
            create_app(
                {
                    "ENV": "production",
                    "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg://user:pass@host/nkabom",
                    "SECRET_KEY": "short",
                    "PUBLIC_BASE_URL": "https://staging.example.com",
                }
            )

    def test_production_app_has_trusted_proxy_and_deployment_headers(self):
        app = create_app(
            {
                "ENV": "production",
                "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg://user:pass@localhost:1/nkabom",
                "SECRET_KEY": "a-production-secret-that-is-at-least-32-characters",
                "PUBLIC_BASE_URL": "https://staging.example.com",
            }
        )

        self.assertEqual("ProxyFix", type(app.wsgi_app).__name__)
        response = app.test_client().get(
            "/health",
            environ_overrides={
                "REMOTE_ADDR": "10.0.0.10",
                "HTTP_X_FORWARDED_FOR": "203.0.113.10",
                "HTTP_X_FORWARDED_PROTO": "https",
            },
        )
        self.assertEqual(503, response.status_code)
        self.assertEqual("nosniff", response.headers["X-Content-Type-Options"])
        self.assertIn("Strict-Transport-Security", response.headers)

    def test_railway_and_container_startup_initialize_before_gunicorn(self):
        config_path = Path(__file__).resolve().parents[1] / "railway.toml"
        with config_path.open("rb") as config_file:
            config = tomllib.load(config_file)

        self.assertEqual(
            ["flask --app wsgi:app db-init"],
            config["deploy"]["preDeployCommand"],
        )
        dockerfile = (config_path.parent / "Dockerfile").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "flask --app wsgi:app db-init && exec gunicorn",
            dockerfile,
        )


if __name__ == "__main__":
    unittest.main()
