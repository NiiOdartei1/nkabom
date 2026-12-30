import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import make_url


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_project_environment():
    return load_dotenv(PROJECT_ROOT / ".env")


load_project_environment()


def normalize_database_uri(uri):
    if uri and uri.startswith("postgres://"):
        uri = "postgresql://" + uri[len("postgres://") :]
    if uri and uri.startswith("postgresql://"):
        return "postgresql+psycopg://" + uri[len("postgresql://") :]
    return uri


def normalize_development_database_uri(uri):
    uri = normalize_database_uri(uri)
    if not uri:
        return uri

    database_url = make_url(uri)
    if database_url.get_backend_name() != "sqlite":
        return database_url.render_as_string(hide_password=False)
    if database_url.database in (None, "", ":memory:"):
        return database_url.render_as_string(hide_password=False)

    database_path = Path(database_url.database).expanduser()
    if not database_path.is_absolute():
        if database_path.parts and database_path.parts[0].casefold() == "instance":
            database_path = PROJECT_ROOT / database_path
        else:
            database_path = PROJECT_ROOT / "instance" / database_path
    return database_url.set(database=str(database_path.resolve())).render_as_string(
        hide_password=False
    )


def get_public_base_url():
    configured_url = os.environ.get("PUBLIC_BASE_URL")
    if configured_url:
        return configured_url

    railway_public_domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN")
    if railway_public_domain:
        railway_public_domain = railway_public_domain.strip().rstrip("/")
        if railway_public_domain.startswith(("http://", "https://")):
            return railway_public_domain
        return f"https://{railway_public_domain}"

    koyeb_public_domain = os.environ.get("KOYEB_PUBLIC_DOMAIN")
    if koyeb_public_domain:
        return f"https://{koyeb_public_domain.rstrip('/')}"

    return "http://localhost:5000"


class BaseConfig:
    SECRET_KEY = os.environ.get("SECRET_KEY", "development-only-secret-change-me")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    WTF_CSRF_ENABLED = True
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_DURATION = timedelta(days=30)
    JSON_SORT_KEYS = False
    PROFESSIONAL_DISCOVERY_WEIGHTS = {
        "skills": 30.0,
        "interests": 20.0,
        "industry": 15.0,
        "mutual_connections": 15.0,
        "experience": 10.0,
        "location": 5.0,
        "profile_completeness": 5.0,
    }
    CAREER_MATCHING_WEIGHTS = {
        "required_skills": 35.0,
        "experience": 20.0,
        "industry": 15.0,
        "preferences": 10.0,
        "location": 10.0,
        "education_certifications": 5.0,
        "interests": 5.0,
    }
    NETWORK_INTELLIGENCE_WEIGHTS = {
        "mutual_connections": 25.0,
        "shared_organizations": 15.0,
        "shared_skills": 15.0,
        "shared_industry": 10.0,
        "shared_interests": 10.0,
        "relevant_experience": 10.0,
        "second_degree": 8.0,
        "location": 5.0,
        "follow_relevance": 2.0,
    }
    FEED_INTELLIGENCE_WEIGHTS = {
        "relationship": 25.0,
        "shared_interests": 20.0,
        "industry": 15.0,
        "topic": 10.0,
        "recency": 20.0,
        "engagement": 10.0,
    }
    FEED_INTELLIGENCE_ENABLED = False
    MAIL_FROM = os.environ.get("MAIL_FROM", "Nkabom <noreply@nkabom.local>")
    SMTP_HOST = os.environ.get("SMTP_HOST")
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
    SMTP_USERNAME = os.environ.get("SMTP_USERNAME")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD")
    SMTP_USE_TLS = os.environ.get("SMTP_USE_TLS", "true").lower() == "true"
    SMTP_USE_SSL = os.environ.get("SMTP_USE_SSL", "false").lower() == "true"
    SMTP_TIMEOUT = int(os.environ.get("SMTP_TIMEOUT", "10"))
    EMAIL_DELIVERY_ENABLED = os.environ.get(
        "EMAIL_DELIVERY_ENABLED", "false"
    ).lower() == "true"
    EMAIL_INFRASTRUCTURE_ENABLED = os.environ.get(
        "EMAIL_INFRASTRUCTURE_ENABLED", "false"
    ).lower() == "true"
    EMAIL_VERIFICATION_REQUIRED = os.environ.get(
        "EMAIL_VERIFICATION_REQUIRED", "false"
    ).lower() == "true"
    EMAIL_CONSOLE_OUTPUT = False
    EMAIL_CREDENTIAL_ENCRYPTION_KEY = os.environ.get(
        "EMAIL_CREDENTIAL_ENCRYPTION_KEY"
    )
    ADMIN_BOOTSTRAP_EMAIL = os.environ.get(
        "ADMIN_BOOTSTRAP_EMAIL", "admin@nkabom.com"
    )
    ADMIN_BOOTSTRAP_FULL_NAME = os.environ.get(
        "ADMIN_BOOTSTRAP_FULL_NAME", "Admin"
    )
    ADMIN_BOOTSTRAP_PASSWORD = os.environ.get("ADMIN_BOOTSTRAP_PASSWORD")
    PUBLIC_BASE_URL = get_public_base_url()
    EMAIL_VERIFICATION_TOKEN_TTL_SECONDS = int(
        os.environ.get("EMAIL_VERIFICATION_TOKEN_TTL_SECONDS", "86400")
    )
    PASSWORD_RESET_TOKEN_TTL_SECONDS = int(
        os.environ.get("PASSWORD_RESET_TOKEN_TTL_SECONDS", "1800")
    )
    AUTH_LOGIN_MAX_ATTEMPTS = int(os.environ.get("AUTH_LOGIN_MAX_ATTEMPTS", "5"))
    AUTH_LOGIN_WINDOW_SECONDS = int(os.environ.get("AUTH_LOGIN_WINDOW_SECONDS", "900"))
    AUTH_LOGIN_ATTEMPT_RETENTION_SECONDS = int(
        os.environ.get("AUTH_LOGIN_ATTEMPT_RETENTION_SECONDS", "86400")
    )
    MAX_PROFILE_IMAGE_BYTES = int(
        os.environ.get("MAX_PROFILE_IMAGE_BYTES", str(5 * 1024 * 1024))
    )
    MAX_PROFILE_IMAGE_PIXELS = int(os.environ.get("MAX_PROFILE_IMAGE_PIXELS", "20000000"))
    PROFILE_MEDIA_ROOT = os.environ.get("PROFILE_MEDIA_ROOT")
    MAX_FEED_MEDIA_BYTES = int(
        os.environ.get("MAX_FEED_MEDIA_BYTES", str(50 * 1024 * 1024))
    )
    MAX_RECRUITMENT_DOCUMENT_BYTES = int(
        os.environ.get("MAX_RECRUITMENT_DOCUMENT_BYTES", str(10 * 1024 * 1024))
    )
    MAX_CONTENT_LENGTH = max(
        int(os.environ.get("MAX_REQUEST_BYTES", str(6 * 1024 * 1024))),
        MAX_FEED_MEDIA_BYTES + 1024 * 1024,
        MAX_RECRUITMENT_DOCUMENT_BYTES + 1024 * 1024,
    )
    RATE_LIMIT_SEARCH = int(os.environ.get("RATE_LIMIT_SEARCH", "60"))
    RATE_LIMIT_CONNECTION_REQUEST = int(
        os.environ.get("RATE_LIMIT_CONNECTION_REQUEST", "20")
    )
    RATE_LIMIT_FOLLOW = int(os.environ.get("RATE_LIMIT_FOLLOW", "60"))
    RATE_LIMIT_POST_CREATE = int(os.environ.get("RATE_LIMIT_POST_CREATE", "15"))
    RATE_LIMIT_INTERACTION = int(os.environ.get("RATE_LIMIT_INTERACTION", "60"))
    RATE_LIMIT_ENGAGEMENT_ANALYTICS = int(
        os.environ.get("RATE_LIMIT_ENGAGEMENT_ANALYTICS", "60")
    )
    RATE_LIMIT_REPORT = int(os.environ.get("RATE_LIMIT_REPORT", "5"))
    RATE_LIMIT_JOB_APPLICATIONS = int(
        os.environ.get("RATE_LIMIT_JOB_APPLICATIONS", "5")
    )
    RATE_LIMIT_ORGANIZATION_CREATION = int(
        os.environ.get("RATE_LIMIT_ORGANIZATION_CREATION", "5")
    )
    RATE_LIMIT_MESSAGES = int(os.environ.get("RATE_LIMIT_MESSAGES", "30"))
    RATE_LIMIT_CONVERSATION_STARTS = int(
        os.environ.get("RATE_LIMIT_CONVERSATION_STARTS", "15")
    )


class DevelopmentConfig(BaseConfig):
    DEBUG = True
    TESTING = False
    EMAIL_CONSOLE_OUTPUT = os.environ.get(
        "EMAIL_CONSOLE_OUTPUT", "true"
    ).lower() == "true"
    SQLALCHEMY_DATABASE_URI = normalize_development_database_uri(
        os.environ.get("DEV_DATABASE_URL", "sqlite:///nkabom-dev.db")
    )

    @classmethod
    def validate(cls, config=None):
        settings = config or cls
        database_uri = (
            settings.get("SQLALCHEMY_DATABASE_URI")
            if isinstance(settings, dict)
            else settings.SQLALCHEMY_DATABASE_URI
        )
        if not isinstance(database_uri, str) or not database_uri:
            raise RuntimeError(
                "DEV_DATABASE_URL must be set to a SQLite or PostgreSQL URL."
            )
        parsed = make_url(database_uri)
        is_supported_sqlite = parsed.get_backend_name() == "sqlite"
        is_supported_postgresql = (
            parsed.get_backend_name() == "postgresql"
            and parsed.drivername in {"postgresql", "postgresql+psycopg"}
        )
        if not (is_supported_sqlite or is_supported_postgresql):
            raise RuntimeError(
                "DEV_DATABASE_URL must use SQLite or PostgreSQL with the psycopg driver."
            )


class ProductionConfig(BaseConfig):
    DEBUG = False
    TESTING = False
    SQLALCHEMY_DATABASE_URI = normalize_database_uri(os.environ.get("DATABASE_URL"))
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True
    PREFERRED_URL_SCHEME = "https"

    @classmethod
    def validate(cls, config=None):
        settings = config or cls
        if isinstance(settings, dict):
            database_uri = settings["SQLALCHEMY_DATABASE_URI"]
            secret_key = settings["SECRET_KEY"]
            public_base_url = settings["PUBLIC_BASE_URL"]
        else:
            database_uri = settings.SQLALCHEMY_DATABASE_URI
            secret_key = settings.SECRET_KEY
            public_base_url = settings.PUBLIC_BASE_URL
        if not isinstance(database_uri, str) or not database_uri:
            raise RuntimeError(
                "DATABASE_URL is required in production; set it to your PostgreSQL service URL."
            )
        if not database_uri.startswith(("postgresql://", "postgresql+")):
            raise RuntimeError("DATABASE_URL must point to PostgreSQL in production")
        if (
            not isinstance(secret_key, str)
            or len(secret_key) < 32
            or "development" in secret_key.lower()
            or "replace-with" in secret_key.lower()
        ):
            raise RuntimeError("A strong production SECRET_KEY must be set")
        if not isinstance(public_base_url, str) or not public_base_url.startswith("https://"):
            raise RuntimeError("PUBLIC_BASE_URL must use HTTPS in production")

CONFIG_BY_NAME = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
}
