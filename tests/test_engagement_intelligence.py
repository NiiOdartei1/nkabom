import unittest
from datetime import date, datetime, time, timedelta, timezone

from argon2 import PasswordHasher
from sqlalchemy import event

from app import create_app
from app.extensions import db, login_manager
from app.models.feed import (
    Comment,
    ContentReport,
    ModerationAction,
    Post,
    PostReaction,
    Repost,
)
from app.models.identity import Administrator, User
from app.models.networking import UserBlock
from app.recommendations.engagement_scoring import score_engagement
from app.recommendations.engagement_services import (
    EngagementError,
    get_platform_engagement,
    get_professional_engagement,
    parse_analytics_window,
    validate_analytics_pagination,
)


class EngagementIntelligenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app({
            "ENV": "development",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "SECRET_KEY": "test-key-not-for-production",
            "TESTING": True,
            "SESSION_PROTECTION": None,
            "WTF_CSRF_ENABLED": False,
            "RATE_LIMIT_ENGAGEMENT_ANALYTICS": 60,
        })
        login_manager.session_protection = None

    def setUp(self):
        self.context = self.app.app_context()
        self.context.push()
        db.session.remove()
        db.drop_all()
        db.create_all()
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

    def make_admin(self, name="Admin"):
        administrator = Administrator(
            email=f"{name.lower()}.{id(self)}@example.test",
            full_name=name,
            password_hash="unused",
            account_active=True,
            role="admin",
        )
        db.session.add(administrator)
        db.session.flush()
        return administrator

    def make_post(
        self,
        author,
        *,
        created_at=None,
        audience="public",
        post_type="text",
        moderation_state="visible",
        deleted_at=None,
    ):
        created_at = created_at or datetime.combine(
            self.today - timedelta(days=2),
            time(hour=12),
            timezone.utc,
        )
        post = Post(
            author_id=author.id,
            content="Original professional post",
            created_at=created_at,
            audience=audience,
            post_type=post_type,
            moderation_state=moderation_state,
            deleted_at=deleted_at,
        )
        db.session.add(post)
        db.session.flush()
        return post

    def add_reaction(self, user, post, reaction_type="like", *, created_at=None):
        db.session.add(PostReaction(
            post_id=post.id,
            user_id=user.id,
            reaction_type=reaction_type,
            created_at=created_at or self.window.start_at + timedelta(days=3),
        ))

    def add_comment(self, user, post, *, created_at=None, deleted_at=None):
        db.session.add(Comment(
            post_id=post.id,
            author_id=user.id,
            content="A useful comment",
            created_at=created_at or self.window.start_at + timedelta(days=3),
            deleted_at=deleted_at,
        ))

    def add_repost(self, user, post, *, created_at=None):
        db.session.add(Repost(
            user_id=user.id,
            original_post_id=post.id,
            original_author_id=post.author_id,
            created_at=created_at or self.window.start_at + timedelta(days=3),
        ))

    def authenticate(self, client, account):
        account.email = account.email.replace("@example.test", "@example.com")
        account.password_hash = PasswordHasher().hash("EngagementTest123!")
        db.session.commit()
        login_path = "/admin/login" if isinstance(account, Administrator) else "/login"
        response = client.post(
            login_path,
            data={
                "email": account.email,
                "password": "EngagementTest123!",
                "remember": "",
                "submit": "",
            },
        )
        self.assertEqual(302, response.status_code, response.get_data(as_text=True))

    def test_professional_totals_distinguish_events_from_unique_people(self):
        author = self.make_user("Owner")
        first = self.make_user("Engager One")
        second = self.make_user("Engager Two")
        post = self.make_post(author, audience="connections")
        self.add_reaction(first, post, "like")
        self.add_reaction(first, post, "support")
        self.add_reaction(author, post, "celebrate")
        self.add_comment(first, post)
        self.add_comment(second, post)
        self.add_repost(second, post)
        db.session.commit()

        result = get_professional_engagement(author, self.window)

        self.assertEqual(1, result["totals"]["published_posts"])
        self.assertEqual(2, result["totals"]["reaction_events"])
        self.assertEqual(2, result["totals"]["comment_events"])
        self.assertEqual(1, result["totals"]["repost_events"])
        self.assertEqual(5, result["totals"]["engagement_events"])
        self.assertEqual(2, result["totals"]["unique_engaged_professionals"])
        self.assertEqual(2, result["by_audience"][0]["unique_engaged_professionals"])

    def test_professional_analytics_excludes_both_block_directions(self):
        owner = self.make_user("Owner")
        blocked_by_owner = self.make_user("Blocked By Owner")
        blocked_owner = self.make_user("Blocked Owner")
        allowed = self.make_user("Allowed Engager")
        post = self.make_post(owner)
        db.session.add_all([
            UserBlock(blocker_id=owner.id, blocked_id=blocked_by_owner.id),
            UserBlock(blocker_id=blocked_owner.id, blocked_id=owner.id),
        ])
        self.add_reaction(blocked_by_owner, post)
        self.add_comment(blocked_owner, post)
        self.add_repost(allowed, post)
        db.session.commit()

        result = get_professional_engagement(owner, self.window)

        self.assertEqual(0, result["totals"]["reaction_events"])
        self.assertEqual(0, result["totals"]["comment_events"])
        self.assertEqual(1, result["totals"]["repost_events"])
        self.assertEqual(1, result["totals"]["unique_engaged_professionals"])

    def test_post_and_interaction_date_windows_are_applied(self):
        author = self.make_user("Owner")
        engager = self.make_user("Engager")
        old_post = self.make_post(
            author,
            created_at=self.window.start_at - timedelta(days=1),
        )
        current_post = self.make_post(author)
        self.add_reaction(engager, old_post)
        self.add_reaction(
            engager,
            current_post,
            reaction_type="support",
            created_at=self.window.start_at - timedelta(days=1),
        )
        self.add_comment(engager, current_post)
        db.session.commit()

        result = get_professional_engagement(author, self.window)

        self.assertEqual(1, result["totals"]["published_posts"])
        self.assertEqual(0, result["totals"]["reaction_events"])
        self.assertEqual(1, result["totals"]["comment_events"])

    def test_deleted_and_moderated_posts_and_comments_are_excluded(self):
        author = self.make_user("Owner")
        engager = self.make_user("Engager")
        visible = self.make_post(author)
        restricted = self.make_post(author, moderation_state="restricted")
        deleted = self.make_post(
            author,
            deleted_at=datetime.now(timezone.utc),
        )
        self.add_reaction(engager, visible)
        self.add_reaction(engager, restricted, "support")
        self.add_reaction(engager, deleted, "celebrate")
        self.add_comment(engager, visible, deleted_at=datetime.now(timezone.utc))
        db.session.commit()

        result = get_professional_engagement(author, self.window)

        self.assertEqual(1, result["totals"]["published_posts"])
        self.assertEqual(1, result["totals"]["reaction_events"])
        self.assertEqual(0, result["totals"]["comment_events"])

    def test_daily_time_series_and_recent_period_counts(self):
        author = self.make_user("Owner")
        engager = self.make_user("Engager")
        post = self.make_post(author)
        recent = datetime.combine(self.today - timedelta(days=1), time(12), timezone.utc)
        previous = datetime.combine(self.today - timedelta(days=10), time(12), timezone.utc)
        self.add_reaction(engager, post, created_at=recent)
        self.add_comment(engager, post, created_at=previous)
        db.session.commit()

        result = get_professional_engagement(author, self.window)
        trend_by_day = {item["date"]: item for item in result["trends"]}

        self.assertEqual(30, len(result["trends"]))
        self.assertEqual(1, trend_by_day[(self.today - timedelta(days=1)).isoformat()]["reactions"])
        self.assertEqual(1, trend_by_day[(self.today - timedelta(days=10)).isoformat()]["comments"])
        self.assertEqual(1, result["recent"]["last_7_days_events"])
        self.assertEqual(1, result["recent"]["preceding_7_days_events"])

    def test_best_posts_are_database_paginated_and_ranked_deterministically(self):
        author = self.make_user("Owner")
        first_engager = self.make_user("Engager One")
        second_engager = self.make_user("Engager Two")
        posts = [self.make_post(author) for _ in range(12)]
        for _ in range(3):
            self.add_comment(first_engager, posts[3])
        self.add_reaction(first_engager, posts[7])
        self.add_reaction(second_engager, posts[7], "support")
        db.session.commit()

        first_page = get_professional_engagement(
            author,
            self.window,
            page=1,
            per_page=5,
        )["best_posts"]
        second_page = get_professional_engagement(
            author,
            self.window,
            page=2,
            per_page=5,
        )["best_posts"]

        self.assertEqual(posts[3].id, first_page.items[0]["id"])
        self.assertEqual(12, first_page.total)
        self.assertTrue(first_page.has_next)
        self.assertEqual(5, len(second_page.items))
        self.assertFalse(
            {post["id"] for post in first_page.items}
            & {post["id"] for post in second_page.items}
        )
        self.assertNotIn("score", first_page.items[0])

    def test_empty_analytics_has_zero_totals_and_complete_zero_filled_series(self):
        author = self.make_user("Owner")
        db.session.commit()

        result = get_professional_engagement(author, self.window)

        self.assertEqual(0, result["totals"]["engagement_events"])
        self.assertEqual(30, len(result["trends"]))
        self.assertTrue(all(day["total"] == 0 for day in result["trends"]))
        self.assertEqual([], result["best_posts"].items)

    def test_scoring_is_deterministic_capped_and_validated(self):
        small = score_engagement(reactions=1, comments=1, reposts=1, unique_users=1)
        large = score_engagement(reactions=500, comments=300, reposts=200, unique_users=500)

        self.assertLess(small, large)
        self.assertEqual(
            large,
            score_engagement(reactions=50, comments=30, reposts=20, unique_users=50),
        )
        self.assertLessEqual(large, 1.0)
        with self.assertRaises(ValueError):
            score_engagement(comments=-1)

    def test_scoring_applies_bounded_recentness_modifier(self):
        interactions = {"reactions": 10, "comments": 5, "reposts": 2, "unique_users": 8}

        recent_score = score_engagement(**interactions, is_recent=True)
        older_score = score_engagement(**interactions, is_recent=False)

        self.assertAlmostEqual(older_score, recent_score * 0.9)
        self.assertLessEqual(recent_score, 1.0)

    def test_date_range_and_pagination_validation(self):
        with self.assertRaises(EngagementError):
            parse_analytics_window("not-a-date", today=self.today)
        with self.assertRaises(EngagementError):
            parse_analytics_window(
                (self.today - timedelta(days=365)).isoformat(),
                self.today.isoformat(),
                today=self.today,
            )
        with self.assertRaises(EngagementError):
            parse_analytics_window(
                self.today.isoformat(),
                (self.today + timedelta(days=1)).isoformat(),
                today=self.today,
            )
        with self.assertRaises(EngagementError):
            validate_analytics_pagination("0", "51")

    def test_professional_api_requires_auth_and_limits_data_to_signed_in_owner(self):
        owner = self.make_user("Owner")
        other = self.make_user("Other")
        engager = self.make_user("Private Engager Name")
        own_post = self.make_post(owner)
        other_post = self.make_post(other)
        self.add_reaction(engager, own_post)
        self.add_comment(engager, other_post)
        db.session.commit()
        path = "/api/v1/recommendations/engagement/me"
        anonymous_client = self.app.test_client()

        self.assertEqual(401, anonymous_client.get(path).status_code)
        client = self.app.test_client()
        self.authenticate(client, owner)
        response = client.get(path)

        self.assertEqual(200, response.status_code, response.get_data(as_text=True))
        payload = response.get_json()["analytics"]
        self.assertEqual(1, payload["totals"]["published_posts"])
        self.assertEqual(1, payload["totals"]["reaction_events"])
        self.assertEqual(0, payload["totals"]["comment_events"])
        self.assertEqual(1, payload["best_posts"]["pagination"]["total"])
        self.assertNotIn("Private Engager Name", response.get_data(as_text=True))
        self.assertNotIn("actor_id", response.get_data(as_text=True))

    def test_professional_api_validates_dates_and_pagination(self):
        owner = self.make_user("Owner")
        db.session.commit()
        client = self.app.test_client()
        self.authenticate(client, owner)

        invalid_date = client.get(
            "/api/v1/recommendations/engagement/me?start_date=bad-date"
        )
        invalid_page = client.get(
            "/api/v1/recommendations/engagement/me?page=0&per_page=51"
        )

        self.assertEqual(400, invalid_date.status_code)
        self.assertEqual("INVALID_DATE_RANGE", invalid_date.get_json()["error"]["code"])
        self.assertEqual(400, invalid_page.status_code)
        self.assertEqual("INVALID_PAGINATION", invalid_page.get_json()["error"]["code"])

    def test_professional_page_renders_empty_state_and_dashboard_data(self):
        owner = self.make_user("Owner")
        db.session.commit()
        client = self.app.test_client()
        self.authenticate(client, owner)

        response = client.get("/analytics/my-content")

        self.assertEqual(200, response.status_code, response.get_data(as_text=True))
        self.assertIn(b"My Content Analytics", response.data)
        self.assertIn(b"No visible posts were published", response.data)

    def test_platform_analytics_separates_events_participants_and_moderation(self):
        author = self.make_user("Post Author")
        engager = self.make_user("Platform Engager")
        post = self.make_post(author)
        self.add_reaction(engager, post)
        report = ContentReport(
            reporter_id=engager.id,
            post_id=post.id,
            reason="spam",
            status="under_review",
            created_at=self.window.start_at + timedelta(days=4),
        )
        user_report = ContentReport(
            reporter_id=engager.id,
            reported_user_id=author.id,
            reason="other",
            status="submitted",
            created_at=self.window.start_at + timedelta(days=4),
        )
        db.session.add_all([report, user_report])
        db.session.flush()
        db.session.add(ModerationAction(
            report_id=report.id,
            administrator_id=self.make_admin().id,
            previous_status="submitted",
            new_status="under_review",
            created_at=self.window.start_at + timedelta(days=5),
        ))
        db.session.commit()

        analytics = get_platform_engagement(self.window)

        self.assertEqual(1, analytics["totals"]["published_posts"])
        self.assertEqual(1, analytics["totals"]["reaction_events"])
        self.assertEqual(2, analytics["totals"]["unique_content_participants"])
        self.assertEqual(1, analytics["moderation"]["reports_submitted"])
        self.assertEqual(1, analytics["moderation"]["moderation_actions"])
        self.assertEqual(
            {"under_review": 1},
            analytics["moderation"]["reports_by_status"],
        )
        self.assertNotIn("Platform Engager", str(analytics))

    def test_admin_api_and_dashboard_enforce_administrator_access(self):
        user = self.make_user("Regular Professional")
        administrator = self.make_admin()
        db.session.commit()
        path = "/api/v1/admin/engagement"
        client = self.app.test_client()
        self.authenticate(client, user)
        denied = client.get(path)
        self.assertEqual(403, denied.status_code)

        admin_client = self.app.test_client()
        self.authenticate(admin_client, administrator)
        response = admin_client.get(path)
        page = admin_client.get("/admin/engagement")

        self.assertEqual(200, response.status_code)
        self.assertIn("unique_content_participants", response.get_json()["analytics"]["totals"])
        self.assertEqual(200, page.status_code)
        self.assertIn(b"Engagement Intelligence", page.data)

    def test_analytics_query_count_does_not_grow_per_post(self):
        author = self.make_user("Owner")
        engager = self.make_user("Engager")
        posts = [self.make_post(author) for _ in range(10)]
        for post in posts:
            self.add_reaction(engager, post)
        db.session.commit()

        query_count = [0]

        def count_query(*_args, **_kwargs):
            query_count[0] += 1

        event.listen(db.engine, "before_cursor_execute", count_query)
        try:
            get_professional_engagement(author, self.window, per_page=1)
            one_post_count = query_count[0]
            query_count[0] = 0
            get_professional_engagement(author, self.window, per_page=10)
            ten_post_count = query_count[0]
        finally:
            event.remove(db.engine, "before_cursor_execute", count_query)

        self.assertLessEqual(ten_post_count, one_post_count + 1)


if __name__ == "__main__":
    unittest.main()
