import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import event

from app import create_app
from app.extensions import db, login_manager
from app.feed.services import list_feed
from app.models.feed import Comment, Post, PostReaction, Repost
from app.models.identity import User
from app.models.networking import Connection, UserBlock
from app.recommendations.feed_scoring import (
    FeedSignals,
    engagement_signal,
    rank_feed_candidates,
    recency_signal,
    score_feed_candidate,
)
from app.recommendations.feed_services import aggregate_feed_engagement


class FeedIntelligenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app({
            "ENV": "development",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "SECRET_KEY": "test-key-not-for-production",
            "TESTING": True,
            "SESSION_PROTECTION": None,
            "WTF_CSRF_ENABLED": False,
            "FEED_INTELLIGENCE_ENABLED": True,
        })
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

    def make_post(self, author, *, audience="public", moderation_state="visible", deleted_at=None):
        post = Post(
            author_id=author.id,
            content="Professional update",
            audience=audience,
            moderation_state=moderation_state,
            deleted_at=deleted_at,
        )
        db.session.add(post)
        db.session.flush()
        return post

    def connect(self, first, second):
        low, high = sorted((first.id, second.id))
        db.session.add(Connection(user_low_id=low, user_high_id=high))
        db.session.flush()

    def test_engagement_aggregation_counts_distinct_users_and_window(self):
        author = self.make_user("Author")
        first = self.make_user("First")
        second = self.make_user("Second")
        post = self.make_post(author)
        old_post_reaction = datetime.now(timezone.utc) - timedelta(days=14)
        db.session.add_all([
            PostReaction(post_id=post.id, user_id=first.id, reaction_type="like"),
            PostReaction(post_id=post.id, user_id=author.id, reaction_type="support"),
            Comment(post_id=post.id, author_id=first.id, content="Useful"),
            Comment(post_id=post.id, author_id=second.id, content="Thanks"),
            Repost(
                user_id=first.id,
                original_post_id=post.id,
                original_author_id=author.id,
            ),
        ])
        db.session.flush()
        old_reaction = db.session.query(PostReaction).filter_by(
            post_id=post.id,
            user_id=first.id,
        ).one()
        old_reaction.created_at = old_post_reaction
        db.session.commit()

        result = aggregate_feed_engagement(
            [post.id],
            since=datetime.now(timezone.utc) - timedelta(days=7),
        )[post.id]

        self.assertEqual(0, result.reaction_count)
        self.assertEqual(2, result.comment_count)
        self.assertEqual(1, result.repost_count)
        self.assertEqual(2, result.unique_engaged_users)

    def test_aggregation_excludes_deleted_moderated_and_inactive_authors(self):
        active = self.make_user("Active")
        engager = self.make_user("Engager")
        restricted = self.make_post(active, moderation_state="restricted")
        deleted = self.make_post(
            active,
            deleted_at=datetime.now(timezone.utc),
        )
        inactive = self.make_user("Inactive")
        inactive.account_active = False
        inactive_post = self.make_post(inactive)
        active_post = self.make_post(active)
        inactive_engager = self.make_user("Inactive Engager")
        inactive_engager.account_active = False
        for post in (restricted, deleted, inactive_post):
            db.session.add(PostReaction(
                post_id=post.id,
                user_id=engager.id,
                reaction_type="like",
            ))
        db.session.add(PostReaction(
            post_id=active_post.id,
            user_id=inactive_engager.id,
            reaction_type="like",
        ))
        db.session.commit()

        self.assertEqual({}, aggregate_feed_engagement(
            [restricted.id, deleted.id, inactive_post.id]
        ))
        self.assertEqual(
            0,
            aggregate_feed_engagement([active_post.id])[active_post.id].reaction_count,
        )

    def test_engagement_aggregation_obeys_viewer_post_visibility_and_blocks(self):
        viewer = self.make_user("Viewer")
        connected_author = self.make_user("Connected Author")
        unconnected_author = self.make_user("Unconnected Author")
        blocked_author = self.make_user("Blocked Author")
        self.connect(viewer, connected_author)
        db.session.add(UserBlock(blocker_id=viewer.id, blocked_id=blocked_author.id))
        connected_post = self.make_post(connected_author, audience="connections")
        unconnected_post = self.make_post(unconnected_author, audience="connections")
        blocked_post = self.make_post(blocked_author)
        db.session.commit()

        result = aggregate_feed_engagement(
            [connected_post.id, unconnected_post.id, blocked_post.id],
            viewer_id=viewer.id,
        )

        self.assertIn(connected_post.id, result)
        self.assertNotIn(unconnected_post.id, result)
        self.assertNotIn(blocked_post.id, result)

    def test_engagement_input_is_bounded_and_validated(self):
        with self.assertRaises(ValueError):
            aggregate_feed_engagement(range(1, 52))
        with self.assertRaises(ValueError):
            aggregate_feed_engagement([0])

    def test_ranking_renormalizes_missing_signals_and_excludes_ineligible(self):
        now = datetime.now(timezone.utc)
        interest_match = FeedSignals(
            post_id=1,
            author_id=1,
            created_at=now,
            shared_interests=1.0,
        )
        relationship_match = FeedSignals(
            post_id=2,
            author_id=2,
            created_at=now,
            relationship=1.0,
        )
        ineligible = FeedSignals(
            post_id=3,
            author_id=3,
            created_at=now,
            relationship=1.0,
            eligible=False,
        )

        self.assertGreater(
            score_feed_candidate(
                interest_match,
                weights={"relationship": 0.0, "shared_interests": 50.0},
            ),
            0.0,
        )
        ranked = rank_feed_candidates(
            [relationship_match, interest_match, ineligible],
            weights={"relationship": 50.0, "shared_interests": 50.0},
        )

        self.assertEqual([1, 2], [candidate.post_id for candidate in ranked])

    def test_ranking_is_deterministic_and_suppresses_repeated_authors(self):
        now = datetime.now(timezone.utc)
        candidates = [
            FeedSignals(post_id=1, author_id=10, created_at=now, relationship=1.0),
            FeedSignals(post_id=2, author_id=10, created_at=now, relationship=1.0),
            FeedSignals(post_id=3, author_id=20, created_at=now, relationship=0.8),
            FeedSignals(post_id=4, author_id=10, created_at=now, relationship=1.0),
        ]

        first = rank_feed_candidates(candidates, max_consecutive_author=1)
        second = rank_feed_candidates(reversed(candidates), max_consecutive_author=1)

        self.assertEqual([1, 3, 2, 4], [candidate.post_id for candidate in first])
        self.assertEqual(
            [candidate.post_id for candidate in first],
            [candidate.post_id for candidate in second],
        )

    def test_recency_and_engagement_signals_are_bounded(self):
        now = datetime.now(timezone.utc)
        self.assertEqual(1.0, recency_signal(now, now=now))
        self.assertEqual(0.5, recency_signal(
            now - timedelta(hours=72),
            now=now,
        ))
        self.assertLess(
            engagement_signal(reactions=1, unique_users=1),
            engagement_signal(comments=10, unique_users=10),
        )
        with self.assertRaises(ValueError):
            engagement_signal(reactions=-1)

    def test_chronological_feed_and_query_count_remain_bounded(self):
        author = self.make_user("Author")
        posts = [self.make_post(author) for _ in range(12)]
        db.session.commit()

        query_count = [0]

        def count_query(*_args, **_kwargs):
            query_count[0] += 1

        event.listen(db.engine, "before_cursor_execute", count_query)
        try:
            list_feed(None, page=1, per_page=1)
            one_item_query_count = query_count[0]
            query_count[0] = 0
            page = list_feed(None, page=1, per_page=20)
            many_item_query_count = query_count[0]
        finally:
            event.remove(db.engine, "before_cursor_execute", count_query)

        self.assertLessEqual(many_item_query_count, one_item_query_count + 1)
        self.assertEqual(
            [post.id for post in reversed(posts)],
            [item["post"]["id"] for item in page.items],
        )

    def test_not_required_user_can_view_own_public_post(self):
        author = User(
            email=f"not.required.{id(self)}@example.com",
            full_name="Not Required",
            password_hash="unused",
            account_active=True,
            email_verified_at=None,
        )
        db.session.add(author)
        db.session.flush()
        post = self.make_post(author)
        db.session.commit()

        own_page = list_feed(author.id)

        self.assertEqual([post.id], [item["post"]["id"] for item in own_page.items])
        anonymous_page = list_feed(None)
        self.assertEqual([], anonymous_page.items)

    def test_feed_eligibility_still_excludes_hidden_moderated_and_deleted_posts(self):
        author = self.make_user("Author")
        public = self.make_post(author)
        self.make_post(author, audience="connections")
        self.make_post(author, moderation_state="restricted")
        self.make_post(author, deleted_at=datetime.now(timezone.utc))
        db.session.commit()

        page = list_feed(None)

        self.assertEqual([public.id], [item["post"]["id"] for item in page.items])

    def test_feed_pagination_preserves_unique_chronological_items(self):
        author = self.make_user("Author")
        posts = [self.make_post(author) for _ in range(7)]
        db.session.commit()

        first_page = list_feed(None, page=1, per_page=3)
        second_page = list_feed(None, page=2, per_page=3)

        first_ids = [item["post"]["id"] for item in first_page.items]
        second_ids = [item["post"]["id"] for item in second_page.items]
        expected_ids = [
            post.id
            for post in sorted(
                posts,
                key=lambda item: (item.created_at, item.id),
                reverse=True,
            )
        ]
        self.assertEqual(3, len(first_ids))
        self.assertEqual(3, len(second_ids))
        self.assertEqual(expected_ids[:3], first_ids)
        self.assertEqual(expected_ids[3:6], second_ids)
        self.assertFalse(set(first_ids) & set(second_ids))
        self.assertEqual(7, first_page.total)
        self.assertTrue(first_page.has_next)
        self.assertTrue(second_page.has_prev)

    def test_existing_reaction_api_still_requires_authentication(self):
        author = self.make_user("Author")
        post = self.make_post(author)
        db.session.commit()

        response = self.app.test_client().post(
            f"/api/v1/feed/posts/{post.id}/reactions",
            json={"reaction_type": "like"},
        )

        self.assertEqual(401, response.status_code)
        self.assertEqual(
            "AUTHENTICATION_REQUIRED",
            response.get_json()["error"]["code"],
        )


if __name__ == "__main__":
    unittest.main()
