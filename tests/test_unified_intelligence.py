import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from math import inf, nan
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

from argon2 import PasswordHasher
from flask import current_app
from sqlalchemy import event, select

from app import create_app
from app.extensions import db, login_manager
from app.models.identity import Administrator, User
from app.models.intelligence import RecommendationEngineSetting
from app.models.networking import Connection
from app.models.organizations import Organization
from app.models.recruitment import Job, JobApplication, SavedJob
from app.recommendations.core import (
    EngineDisabledError,
    IntelligenceError,
    normalize_weights,
    validate_scoring_weights,
)
from app.recommendations.career_services import (
    recommend_candidates_for_job,
    recommend_jobs_for_user,
)
from app.recommendations.engine_registry import (
    get_engine_registry,
    require_engine_enabled,
    update_engine_setting,
)
from app.recommendations.evaluation import aggregate_platform_outcomes
from app.recommendations.engagement_services import parse_analytics_window
from app.recommendations.feed_scoring import rank_feed_candidates
from app.recommendations.network_services import recommend_network
from app.recommendations.observability import (
    _count_query,
    instrument_engine,
    metrics_snapshot,
    reset_metrics,
)
from app.recommendations.scoring import DEFAULT_SIGNAL_WEIGHTS


class UnifiedIntelligenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(
            {
                "ENV": "development",
                "SQLALCHEMY_DATABASE_URI": "sqlite://",
                "SECRET_KEY": "unified-intelligence-test-key",
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "FEED_INTELLIGENCE_ENABLED": False,
            }
        )
        login_manager.session_protection = None

    def setUp(self):
        self.context = self.app.app_context()
        self.context.push()
        db.session.remove()
        db.drop_all()
        db.create_all()
        reset_metrics()
        self.today = datetime.now(timezone.utc).date()
        self.window = parse_analytics_window(
            (self.today - timedelta(days=29)).isoformat(),
            self.today.isoformat(),
            today=self.today,
        )

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def make_user(self, name):
        user = User(
            email=f"{name.lower().replace(' ', '.')}.{id(self)}@example.test",
            full_name=name,
            password_hash="unused",
            account_active=True,
            email_verified_at=datetime.now(timezone.utc),
        )
        db.session.add(user)
        db.session.flush()
        return user

    def make_admin(self, role="admin"):
        administrator = Administrator(
            email=f"admin-{role}-{id(self)}@example.com",
            full_name="Test Administrator",
            password_hash=PasswordHasher().hash("UnifiedTest123!"),
            account_active=True,
            role=role,
        )
        db.session.add(administrator)
        db.session.commit()
        return administrator

    def login_admin(self, client, administrator):
        response = client.post(
            "/admin/login",
            data={
                "email": administrator.email,
                "password": "UnifiedTest123!",
                "remember": "",
                "submit": "",
            },
        )
        self.assertEqual(302, response.status_code, response.get_data(as_text=True))

    def login_user(self, client, user):
        user.email = user.email.replace("@example.test", "@example.com")
        user.password_hash = PasswordHasher().hash("UnifiedTest123!")
        db.session.commit()
        response = client.post(
            "/login",
            data={
                "email": user.email,
                "password": "UnifiedTest123!",
                "remember": "",
                "submit": "",
            },
        )
        self.assertEqual(302, response.status_code, response.get_data(as_text=True))

    def test_registry_lists_engines_with_engine_specific_configuration(self):
        engines = {engine["key"]: engine for engine in get_engine_registry()}

        self.assertEqual(
            {
                "professional_discovery",
                "career_matching",
                "networking",
                "feed_intelligence",
                "engagement_intelligence",
            },
            set(engines),
        )
        self.assertTrue(engines["professional_discovery"]["enabled"])
        self.assertTrue(engines["career_matching"]["enabled"])
        self.assertTrue(engines["networking"]["enabled"])
        self.assertFalse(engines["feed_intelligence"]["enabled"])
        self.assertFalse(engines["feed_intelligence"]["production_path"])
        self.assertTrue(engines["engagement_intelligence"]["enabled"])
        self.assertFalse(engines["engagement_intelligence"]["controllable"])
        self.assertAlmostEqual(
            100.0,
            sum(engines["professional_discovery"]["weights"].values()),
        )

    def test_registry_loads_persisted_settings_in_one_query(self):
        statement_count = 0

        def count_statements(*_args, **_kwargs):
            nonlocal statement_count
            statement_count += 1

        event.listen(db.engine, "before_cursor_execute", count_statements)
        try:
            get_engine_registry()
        finally:
            event.remove(db.engine, "before_cursor_execute", count_statements)

        self.assertEqual(1, statement_count)

    def test_incomplete_persisted_weights_use_defaults_but_invalid_values_fail(self):
        db.session.add(
            RecommendationEngineSetting(
                engine_key="professional_discovery",
                enabled=True,
                weights={"skills": 100},
            )
        )
        db.session.commit()

        engine = next(
            item
            for item in get_engine_registry()
            if item["key"] == "professional_discovery"
        )
        self.assertAlmostEqual(100.0, sum(engine["weights"].values()))
        self.assertGreater(engine["weights"]["skills"], engine["weights"]["interests"])

        setting = db.session.get(
            RecommendationEngineSetting,
            "professional_discovery",
        )
        setting.weights = {"skills": "invalid"}
        db.session.commit()

        with self.assertRaises(IntelligenceError) as raised:
            get_engine_registry()
        self.assertEqual("INVALID_ENGINE_CONFIGURATION", raised.exception.code)
    def test_weight_validation_is_strict_and_normalization_preserves_missing_defaults(self):
        normalized = normalize_weights(
            {"skills": 100},
            DEFAULT_SIGNAL_WEIGHTS,
            label="recommendation",
        )
        self.assertAlmostEqual(1.0, sum(normalized.values()))
        self.assertGreater(normalized["skills"], normalized["interests"])

        with self.assertRaises(ValueError):
            validate_scoring_weights(
                {"skills": -1},
                DEFAULT_SIGNAL_WEIGHTS,
                label="professional_discovery",
            )
        with self.assertRaises(ValueError):
            validate_scoring_weights(
                {"unknown": 10},
                DEFAULT_SIGNAL_WEIGHTS,
                label="professional_discovery",
            )
        with self.assertRaises(ValueError):
            validate_scoring_weights(
                {signal: 0 for signal in DEFAULT_SIGNAL_WEIGHTS},
                DEFAULT_SIGNAL_WEIGHTS,
                label="professional_discovery",
            )
        for invalid in (
            {"skills": 10},
            {**DEFAULT_SIGNAL_WEIGHTS, "extra": 1},
            {
                **DEFAULT_SIGNAL_WEIGHTS,
                "skills": inf,
            },
            {
                **DEFAULT_SIGNAL_WEIGHTS,
                "skills": nan,
            },
            {
                **DEFAULT_SIGNAL_WEIGHTS,
                "skills": -1,
            },
            {
                **DEFAULT_SIGNAL_WEIGHTS,
                "skills": 0,
                "interests": 0,
                "industry": 0,
                "mutual_connections": 0,
                "experience": 0,
                "location": 0,
                "profile_completeness": 0,
            },
        ):
            with self.subTest(weights=invalid), self.assertRaises(ValueError):
                validate_scoring_weights(
                    invalid,
                    DEFAULT_SIGNAL_WEIGHTS,
                    label="professional_discovery",
                )

    def test_persistent_engine_settings_disable_recommendation_execution(self):
        admin = self.make_admin("superadmin")
        weights = {
            signal: 0
            for signal in DEFAULT_SIGNAL_WEIGHTS
        }
        weights["skills"] = 60
        weights["interests"] = 40
        update_engine_setting(
            "professional_discovery",
            enabled=False,
            weights=weights,
            updated_by=admin,
        )
        db.session.commit()

        with self.assertRaises(EngineDisabledError):
            require_engine_enabled("professional_discovery")

        engine = next(
            item
            for item in get_engine_registry()
            if item["key"] == "professional_discovery"
        )
        self.assertFalse(engine["enabled"])
        self.assertEqual(60.0, engine["weights"]["skills"])
        self.assertEqual(40.0, engine["weights"]["interests"])
        self.assertTrue(engine["controllable"])

    def test_database_settings_fail_closed_when_the_store_is_unavailable(self):
        from sqlalchemy.exc import OperationalError

        with patch(
            "app.recommendations.engine_registry._setting",
            side_effect=OperationalError("select", {}, RuntimeError("offline")),
        ):
            with self.assertRaises(OperationalError):
                require_engine_enabled("professional_discovery")

    def test_disabled_engine_endpoint_returns_consistent_api_error(self):
        user = self.make_user("Recommendation Caller")
        update_engine_setting("professional_discovery", enabled=False)
        db.session.commit()
        client = self.app.test_client()
        self.login_user(client, user)

        response = client.get("/api/v1/recommendations/professionals")

        self.assertEqual(503, response.status_code)
        self.assertEqual(
            "ENGINE_DISABLED",
            response.get_json()["error"]["code"],
        )

    def test_disabled_recommendation_engines_stop_before_candidate_retrieval(self):
        user = self.make_user("Disabled Engine Caller")
        for engine_key in (
            "professional_discovery",
            "career_matching",
            "networking",
        ):
            update_engine_setting(engine_key, enabled=False)
        db.session.commit()

        calls = (
            lambda: require_engine_enabled("professional_discovery"),
            lambda: recommend_jobs_for_user(user),
            lambda: recommend_candidates_for_job(user, 1),
            lambda: recommend_network(user.id),
        )
        for call in calls:
            with self.subTest(call=call), self.assertRaises(EngineDisabledError):
                call()

    def test_feed_scoring_is_gated_and_does_not_change_default_feed_order(self):
        with self.assertRaises(EngineDisabledError):
            rank_feed_candidates([])

        self.assertEqual(
            False,
            current_app.config["FEED_INTELLIGENCE_ENABLED"],
        )

    def test_disabled_recommendation_widgets_do_not_break_primary_pages(self):
        user = self.make_user("Page Viewer")
        update_engine_setting("professional_discovery", enabled=False)
        update_engine_setting("career_matching", enabled=False)
        db.session.commit()
        client = self.app.test_client()
        self.login_user(client, user)

        self.assertEqual(200, client.get("/feed").status_code)
        self.assertEqual(200, client.get("/jobs").status_code)

    def test_admin_registry_is_authorized_and_changes_require_superadmin(self):
        ordinary_admin = self.make_admin("admin")
        client = self.app.test_client()
        self.login_admin(client, ordinary_admin)

        self.assertEqual(200, client.get("/api/v1/admin/intelligence").status_code)
        denied = client.put(
            "/api/v1/admin/intelligence/engines/professional_discovery",
            json={"enabled": False},
        )
        self.assertEqual(403, denied.status_code)

    def test_superadmin_can_update_persistent_engine_settings(self):
        superadmin = self.make_admin("superadmin")
        superadmin_client = self.app.test_client()
        self.login_admin(superadmin_client, superadmin)
        weights = {signal: 0 for signal in DEFAULT_SIGNAL_WEIGHTS}
        weights["skills"] = 8
        weights["interests"] = 2
        response = superadmin_client.put(
            "/api/v1/admin/intelligence/engines/professional_discovery",
            json={"enabled": False, "weights": weights},
        )

        self.assertEqual(200, response.status_code, response.get_data(as_text=True))
        self.assertFalse(response.get_json()["setting"]["enabled"])
        self.assertEqual(80.0, response.get_json()["setting"]["weights"]["skills"])
        self.assertEqual(20.0, response.get_json()["setting"]["weights"]["interests"])
        self.assertEqual(
            200,
            superadmin_client.get("/admin/intelligence").status_code,
        )
        form_weights = {
            signal: ("80" if signal == "skills" else "20" if signal == "interests" else "0")
            for signal in DEFAULT_SIGNAL_WEIGHTS
        }
        form_response = superadmin_client.post(
            "/admin/intelligence/engines/professional_discovery",
            data={
                "enabled": ["false", "true"],
                **{f"weight_{signal}": value for signal, value in form_weights.items()},
            },
        )
        setting = db.session.get(
            RecommendationEngineSetting,
            "professional_discovery",
        )
        self.assertEqual(302, form_response.status_code)
        self.assertTrue(setting.enabled)
        self.assertEqual(80.0, setting.weights["skills"])
        self.assertEqual(20.0, setting.weights["interests"])

    def test_admin_settings_api_rejects_invalid_weights(self):
        superadmin = self.make_admin("superadmin")
        client = self.app.test_client()
        self.login_admin(client, superadmin)
        response = client.put(
            "/api/v1/admin/intelligence/engines/networking",
            json={
                "weights": {
                    signal: 0
                    for signal in DEFAULT_SIGNAL_WEIGHTS
                }
            },
        )
        self.assertEqual(400, response.status_code)
        self.assertEqual(
            "INVALID_ENGINE_WEIGHTS",
            response.get_json()["error"]["code"],
        )

    def test_unknown_engine_settings_are_not_found(self):
        superadmin = self.make_admin("superadmin")
        client = self.app.test_client()
        self.login_admin(client, superadmin)

        response = client.put(
            "/api/v1/admin/intelligence/engines/not_registered",
            json={"enabled": False},
        )

        self.assertEqual(404, response.status_code)
        self.assertEqual("UNKNOWN_ENGINE", response.get_json()["error"]["code"])

    def test_admin_dashboard_database_errors_are_sanitized(self):
        superadmin = self.make_admin("superadmin")
        client = self.app.test_client()
        self.login_admin(client, superadmin)
        from sqlalchemy.exc import OperationalError

        with patch(
            "app.admin.routes.get_engine_registry",
            side_effect=OperationalError("select", {}, RuntimeError("SQL SECRET")),
        ):
            response = client.get("/api/v1/admin/intelligence")

        self.assertEqual(503, response.status_code)
        self.assertNotIn(b"SQL SECRET", response.data)
        self.assertEqual(
            "INTELLIGENCE_UNAVAILABLE",
            response.get_json()["error"]["code"],
        )
    def test_admin_settings_api_requires_csrf_protection(self):
        superadmin = self.make_admin("superadmin")
        client = self.app.test_client()
        self.login_admin(client, superadmin)
        self.app.config["WTF_CSRF_ENABLED"] = True
        try:
            response = client.put(
                "/api/v1/admin/intelligence/engines/professional_discovery",
                json={"enabled": False},
            )
        finally:
            self.app.config["WTF_CSRF_ENABLED"] = False

        self.assertEqual(400, response.status_code)

    def test_outcome_aggregates_are_separate_and_not_attributed_to_recommendations(self):
        first = self.make_user("First")
        second = self.make_user("Second")
        db.session.add(
            Connection(
                user_low_id=min(first.id, second.id),
                user_high_id=max(first.id, second.id),
                created_at=datetime.combine(
                    self.today - timedelta(days=2),
                    time(hour=12),
                    timezone.utc,
                ),
            )
        )

        organization = Organization(
            name="Example Organization",
            normalized_name="example organization",
            slug=f"example-{id(self)}",
        )
        db.session.add(organization)
        db.session.flush()
        job = Job(
            organization_id=organization.id,
            created_by_id=first.id,
            title="Professional role",
            description="Role description",
            employment_type="full_time",
            work_arrangement="on_site",
            status="published",
        )
        db.session.add(job)
        db.session.flush()
        created_at = datetime.combine(
            self.today - timedelta(days=1),
            time(hour=12),
            timezone.utc,
        )
        db.session.add_all(
            [
                SavedJob(user_id=first.id, job_id=job.id, created_at=created_at),
                JobApplication(
                    job_id=job.id,
                    applicant_id=second.id,
                    submitted_at=created_at,
                ),
            ]
        )
        db.session.commit()

        results = aggregate_platform_outcomes(self.window)

        self.assertFalse(results["attributed_to_recommendations"])
        self.assertEqual(1, results["successful_connections"])
        self.assertEqual(1, results["saved_jobs"])
        self.assertEqual(1, results["applications_submitted"])
        self.assertNotIn("users", str(results))

    def test_performance_instrumentation_keeps_only_aggregate_counts(self):
        @instrument_engine("networking")
        def execute_example():
            db.session.execute(select(1))
            return SimpleNamespace(
                items=[{"id": 1}, {"id": 2}],
                total=4,
                page=2,
                per_page=2,
            )

        execute_example()
        metrics = metrics_snapshot()["networking"]

        self.assertEqual(1, metrics["request_count"])
        self.assertEqual(2, metrics["recommendations_returned"])
        self.assertEqual(1, metrics["total_query_count"])
        self.assertEqual(4, metrics["candidate_pool_max"])
        self.assertEqual(2, metrics["page_max"])
        self.assertNotIn("user_id", str(metrics))
        self.assertEqual(
            "this application worker since process start",
            metrics["measurement_scope"],
        )
        self.assertFalse(
            event.contains(db.engine, "before_cursor_execute", _count_query)
        )

    def test_empty_results_are_measured_and_query_listener_is_removed(self):
        @instrument_engine("networking")
        def execute_empty():
            db.session.execute(select(1))
            return SimpleNamespace(items=[], total=0, page=1, per_page=20)

        execute_empty()

        metrics = metrics_snapshot()["networking"]
        self.assertEqual(1, metrics["empty_results"])
        self.assertEqual(0, metrics["recommendations_returned"])
        self.assertEqual(1, metrics["total_query_count"])
        self.assertFalse(
            event.contains(db.engine, "before_cursor_execute", _count_query)
        )

    def test_concurrent_instrumentation_counts_each_request_and_query_once(self):
        worker_count = 6
        barrier = Barrier(worker_count)

        @instrument_engine("networking")
        def execute_concurrently():
            barrier.wait(timeout=10)
            db.session.execute(select(1))
            return SimpleNamespace(items=[1], total=1, page=1, per_page=1)

        def run_in_app_context():
            with self.app.app_context():
                return execute_concurrently()

        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            list(executor.map(lambda _: run_in_app_context(), range(worker_count)))

        metrics = metrics_snapshot()["networking"]
        self.assertEqual(worker_count, metrics["request_count"])
        self.assertEqual(worker_count, metrics["total_query_count"])
        self.assertFalse(
            event.contains(db.engine, "before_cursor_execute", _count_query)
        )

    def test_execution_errors_are_counted_without_recording_user_payloads(self):
        @instrument_engine("career_matching")
        def fail_execution():
            raise RuntimeError("private query details should not be retained")

        with self.assertRaises(RuntimeError):
            fail_execution()

        metrics = metrics_snapshot()["career_matching"]
        self.assertEqual(1, metrics["request_count"])
        self.assertEqual(1, metrics["error_count"])
        self.assertNotIn("private query details", str(metrics))
        self.assertFalse(
            event.contains(db.engine, "before_cursor_execute", _count_query)
        )

    def test_read_only_engine_settings_cannot_be_changed(self):
        with self.assertRaises(IntelligenceError) as raised:
            update_engine_setting(
                "engagement_intelligence",
                enabled=False,
                updated_by=self.make_admin("superadmin"),
            )
        self.assertEqual("ENGINE_SETTINGS_READ_ONLY", raised.exception.code)


if __name__ == "__main__":
    unittest.main()
