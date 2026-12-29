import re
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import event

from app import create_app
from app.extensions import db, login_manager
from app.models.communication import Notification, UserDashboardPreference
from app.models.identity import User
from app.models.intelligence import RecommendationEngineSetting
from app.models.professional import ProfessionalProfile
from app.recommendations.core import IntelligenceError


class PersonalizedDashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(
            {
                "ENV": "development",
                "SQLALCHEMY_DATABASE_URI": "sqlite://",
                "SECRET_KEY": "test-key-not-for-production",
                "TESTING": True,
                "SESSION_PROTECTION": None,
                "WTF_CSRF_ENABLED": True,
            }
        )
        login_manager.session_protection = None

    def setUp(self):
        self.context = self.app.app_context()
        self.context.push()
        db.session.remove()
        db.drop_all()
        db.create_all()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def make_user(self, name):
        user = User(
            email=f"{name.lower()}.{id(self)}@example.test",
            full_name=name,
            password_hash="unused",
            account_active=True,
            email_verified_at=datetime.now(timezone.utc),
        )
        db.session.add(user)
        db.session.flush()
        return user

    def authenticated_client(self, user):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_user_id"] = user.get_id()
            session["_fresh"] = True
        return client

    def csrf_token(self, response):
        match = re.search(
            rb'name="csrf_token" type="hidden" value="([^"]+)"',
            response.data,
        )
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def test_personalized_dashboard_uses_authenticated_user(self):
        user = self.make_user("Professional")
        db.session.commit()
        dashboard = self.authenticated_client(user).get("/feed")

        self.assertEqual(200, dashboard.status_code)
        self.assertIn(b"Welcome back, Professional", dashboard.data)
        self.assertIn(b"Grow your professional profile", dashboard.data)
        self.assertIn(b"Add skills", dashboard.data)

    def test_anonymous_feed_does_not_render_personalized_dashboard(self):
        response = self.app.test_client().get("/feed")

        self.assertEqual(200, response.status_code)
        self.assertNotIn(b"Dashboard preferences", response.data)

    def test_deployment_security_headers_and_fresh_database_cli_guard(self):
        response = self.app.test_client().get("/health")
        self.assertEqual(
            "nosniff",
            response.headers.get("X-Content-Type-Options"),
        )
        self.assertEqual(
            "SAMEORIGIN",
            response.headers.get("X-Frame-Options"),
        )
        runner = self.app.test_cli_runner()
        result = runner.invoke(args=["db-init-fresh"])
        self.assertNotEqual(0, result.exit_code)
        self.assertIn(
            "restricted to PostgreSQL",
            result.output,
        )

    def test_text_only_post_accepts_empty_media_input(self):
        user = self.make_user("Post Author")
        db.session.commit()
        client = self.authenticated_client(user)
        page = client.get("/feed/posts/new")
        match = re.search(
            rb'name="csrf_token" type="hidden" value="([^"]+)"',
            page.data,
        )
        self.assertIsNotNone(match)

        response = client.post(
            "/feed/posts/new",
            data={
                "csrf_token": match.group(1).decode(),
                "content": "A real text-only professional update.",
                "audience": "public",
            },
            follow_redirects=True,
        )

        self.assertEqual(200, response.status_code)
        self.assertIn(b"A real text-only professional update.", response.data)

    def test_registration_creates_default_persisted_dashboard_preferences(self):
        from app.auth.services import register_user

        user, _ = register_user(
            "New Professional",
            "new.professional@example.com",
            "A-long-valid-password-2026",
        )

        preferences = db.session.get(UserDashboardPreference, user.id)

        self.assertIsNotNone(preferences)
        self.assertTrue(preferences.show_professionals)
        self.assertTrue(preferences.show_jobs)
        self.assertTrue(preferences.show_development)
        self.assertTrue(preferences.show_networking)

    def test_disabled_recommendation_engine_is_not_rendered(self):
        user = self.make_user("Viewer")
        db.session.add(
            RecommendationEngineSetting(
                engine_key="professional_discovery",
                enabled=False,
                weights={},
            )
        )
        db.session.commit()

        response = self.authenticated_client(user).get("/feed")

        self.assertEqual(200, response.status_code)
        self.assertNotIn(
            b'class="nk-rail-heading">Recommended professionals',
            response.data,
        )

    def test_profile_completion_and_development_items_use_saved_profile_data(self):
        user = self.make_user("Profile Owner")
        db.session.add(
            ProfessionalProfile(
                user_id=user.id,
                headline="Product Designer",
                about="Designing accessible products.",
                country_code="US",
                visibility="public",
            )
        )
        db.session.commit()

        response = self.authenticated_client(user).get("/feed")

        self.assertIn(b"67%", response.data)
        self.assertIn(b"Add skills", response.data)
        self.assertIn(b"Add work experience", response.data)
        self.assertNotIn(b"Add a professional headline", response.data)

    def test_recommendation_service_failure_does_not_break_other_dashboard_sections(self):
        user = self.make_user("Viewer")
        db.session.commit()
        with patch(
            "app.feed.dashboard.recommend_professionals",
            side_effect=IntelligenceError("TEMPORARY_FAILURE", "Unavailable."),
        ):
            response = self.authenticated_client(user).get("/feed")

        self.assertEqual(200, response.status_code)
        self.assertIn(b"Recommendations are temporarily unavailable", response.data)
        self.assertIn(b'class="nk-rail-heading">Recommended jobs', response.data)

    def test_dashboard_notification_preview_preserves_unread_state(self):
        user = self.make_user("Notifier")
        notification = Notification(
            recipient_id=user.id,
            event_type="system_update",
            category="system",
            target_type="none",
            message="Dashboard notification preview",
        )
        db.session.add(notification)
        db.session.commit()

        response = self.authenticated_client(user).get("/feed")

        self.assertIn(b"Dashboard notification preview", response.data)
        self.assertIsNone(db.session.get(Notification, notification.id).read_at)

    def test_dashboard_preferences_require_csrf_and_are_user_scoped(self):
        first_user = self.make_user("First")
        second_user = self.make_user("Second")
        db.session.commit()
        client = self.authenticated_client(first_user)
        page = client.get("/feed")

        rejected = client.post(
            "/feed/preferences",
            data={"show_jobs": "y"},
        )
        saved = client.post(
            "/feed/preferences",
            data={
                "csrf_token": self.csrf_token(page),
                "submit": "Save dashboard preferences",
            },
            follow_redirects=True,
        )

        self.assertEqual(400, rejected.status_code)
        self.assertEqual(200, saved.status_code)
        self.assertIn(b"Dashboard preferences saved", saved.data)
        first_preferences = db.session.get(UserDashboardPreference, first_user.id)
        second_preferences = db.session.get(UserDashboardPreference, second_user.id)
        self.assertIsNotNone(first_preferences)
        self.assertFalse(first_preferences.show_professionals)
        self.assertFalse(first_preferences.show_jobs)
        self.assertFalse(first_preferences.show_development)
        self.assertFalse(first_preferences.show_networking)
        self.assertIsNone(second_preferences)
        self.assertNotIn(b'class="nk-rail-heading">Recommended jobs', saved.data)

    def test_dashboard_fetches_each_recommendation_service_once_with_bounded_queries(self):
        user = self.make_user("Viewer")
        db.session.commit()
        statement_count = 0

        def count_statements(*args, **kwargs):
            nonlocal statement_count
            statement_count += 1

        event.listen(db.engine, "before_cursor_execute", count_statements)
        try:
            with (
                patch(
                    "app.feed.dashboard.recommend_professionals",
                    return_value=SimpleNamespace(items=[]),
                ) as discovery,
                patch(
                    "app.feed.dashboard.recommend_network",
                    return_value=SimpleNamespace(items=[]),
                ) as networking,
                patch(
                    "app.feed.dashboard.recommend_jobs_for_user",
                    return_value=SimpleNamespace(items=[]),
                ) as career,
            ):
                response = self.authenticated_client(user).get("/feed")
        finally:
            event.remove(db.engine, "before_cursor_execute", count_statements)

        self.assertEqual(200, response.status_code)
        self.assertEqual(1, discovery.call_count)
        self.assertEqual(1, networking.call_count)
        self.assertEqual(1, career.call_count)
        self.assertLessEqual(statement_count, 25)


if __name__ == "__main__":
    unittest.main()
