import json
import re
import unittest
from datetime import datetime, timezone
from html import unescape

from flask import g
from sqlalchemy import func, select

from app.extensions import db, login_manager
from app.models.communication import Message
from app.models.feed import Comment, Post, PostReaction, Repost
from app.models.identity import User
from app.models.professional import ProfessionalProfile
from tests.postgres_test_support import (
    create_test_app,
    drop_test_schema,
    reset_test_schema,
)


class PostActionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_test_app(
            {
                "SECRET_KEY": "post-actions-test-secret",
                "SESSION_PROTECTION": None,
                "WTF_CSRF_ENABLED": True,
            }
        )
        login_manager.session_protection = None

    def setUp(self):
        self.context = self.app.app_context()
        self.context.push()
        reset_test_schema()

    def tearDown(self):
        drop_test_schema()
        self.context.pop()

    def make_user(self, name):
        user = User(
            email=f"{name.casefold().replace(' ', '.')}.{id(self)}@example.test",
            full_name=name,
            password_hash="unused",
            account_active=True,
            email_verified_at=datetime.now(timezone.utc),
        )
        db.session.add(user)
        db.session.flush()
        db.session.add(
            ProfessionalProfile(
                user_id=user.id,
                headline=f"{name} professional",
                about="A public profile for post interaction tests.",
                visibility="public",
                show_skills=True,
                show_employment=True,
                show_education=True,
                show_location=True,
            )
        )
        db.session.flush()
        return user

    def make_post(self, author, content="Post action integration marker"):
        post = Post(
            author_id=author.id,
            content=content,
            audience="public",
            moderation_state="visible",
        )
        db.session.add(post)
        db.session.commit()
        return post

    def client_as(self, user):
        db.session.commit()
        g.pop("_login_user", None)
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_user_id"] = user.get_id()
            session["_fresh"] = True
        return client

    def csrf_token(self, client):
        response = client.get("/feed")
        self.assertEqual(200, response.status_code)
        match = re.search(rb'data-csrf-token="([^"]+)"', response.data)
        if match is None:
            self.fail("The feed did not render the post actions CSRF token.")
        return match.group(1).decode()

    def test_shared_action_bar_renders_in_feed_search_and_discussion(self):
        author = self.make_user("Action Author")
        viewer = self.make_user("Action Viewer")
        post = self.make_post(author)
        client = self.client_as(viewer)

        pages = (
            client.get("/feed"),
            client.get("/search?q=Post+action+integration"),
            client.get(f"/feed/posts/{post.id}/comments"),
        )
        for response in pages:
            self.assertEqual(200, response.status_code)
            self.assertIn(b'data-post-actions', response.data)
            self.assertIn(b'data-reaction-summary', response.data)
            self.assertIn(b'data-current-reaction-icon', response.data)
            for label in (b"React", b"Comment", b"Repost", b"Send"):
                self.assertIn(label, response.data)
            for reaction_type in (
                b"like",
                b"celebrate",
                b"support",
                b"love",
                b"insightful",
                b"funny",
            ):
                self.assertIn(b'data-reaction-type="' + reaction_type + b'"', response.data)

    def test_reaction_summary_counts_and_orders_reactions_by_type(self):
        author = self.make_user("Reaction Summary Author")
        first_member = self.make_user("Reaction Summary First")
        second_member = self.make_user("Reaction Summary Second")
        third_member = self.make_user("Reaction Summary Third")
        post = self.make_post(author)
        url = f"/api/v1/feed/posts/{post.id}/reactions"

        for member, reaction_type in (
            (first_member, "like"),
            (second_member, "like"),
            (third_member, "celebrate"),
        ):
            client = self.client_as(member)
            response = client.post(
                url,
                json={"reaction_type": reaction_type},
                headers={"X-CSRFToken": self.csrf_token(client)},
            )
            self.assertIn(response.status_code, (200, 201))

        summary = response.get_json()["post"]
        self.assertEqual(3, summary["reaction_count"])
        self.assertEqual(
            [
                {"reaction_type": "like", "count": 2},
                {"reaction_type": "celebrate", "count": 1},
            ],
            summary["reaction_summary"],
        )

        client = self.client_as(second_member)
        changed = client.post(
            url,
            json={"reaction_type": "celebrate"},
            headers={"X-CSRFToken": self.csrf_token(client)},
        )
        self.assertEqual(200, changed.status_code)
        self.assertEqual(
            [
                {"reaction_type": "celebrate", "count": 2},
                {"reaction_type": "like", "count": 1},
            ],
            changed.get_json()["post"]["reaction_summary"],
        )

        feed = client.get("/feed")
        self.assertEqual(200, feed.status_code)
        self.assertIn(b'data-summary-reaction="celebrate"', feed.data)
        self.assertIn(b'data-summary-reaction="like"', feed.data)
        summary_state = re.search(
            rb'data-reaction-summary-state="([^"]+)"',
            feed.data,
        )
        self.assertIsNotNone(summary_state)
        self.assertEqual(
            [
                {"reaction_type": "celebrate", "count": 2},
                {"reaction_type": "like", "count": 1},
            ],
            json.loads(unescape(summary_state.group(1).decode())),
        )

    def test_reactions_are_single_select_idempotent_and_support_all_six_types(self):
        author = self.make_user("Reaction Author")
        member = self.make_user("Reaction Member")
        post = self.make_post(author)
        client = self.client_as(member)
        token = self.csrf_token(client)
        url = f"/api/v1/feed/posts/{post.id}/reactions"
        kinds = ("like", "celebrate", "support", "love", "insightful", "funny")

        rejected = client.post(
            url,
            json={"reaction_type": "wow"},
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(400, rejected.status_code)

        for index, reaction_type in enumerate(kinds):
            response = client.post(
                url,
                json={"reaction_type": reaction_type},
                headers={"X-CSRFToken": token},
            )
            self.assertEqual(201 if index == 0 else 200, response.status_code)
            self.assertEqual(reaction_type, response.get_json()["post"]["current_reaction"])
            self.assertEqual(1, response.get_json()["post"]["reaction_count"])

        duplicate = client.post(
            url,
            json={"reaction_type": "funny"},
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(200, duplicate.status_code)
        self.assertEqual(
            1,
            db.session.scalar(
                select(func.count(PostReaction.id)).where(
                    PostReaction.post_id == post.id,
                    PostReaction.user_id == member.id,
                )
            ),
        )

        removed = client.delete(
            f"{url}/funny",
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(200, removed.status_code)
        self.assertIsNone(removed.get_json()["post"]["current_reaction"])
        self.assertEqual(0, removed.get_json()["post"]["reaction_count"])

    def test_legacy_multiple_reactions_remain_until_member_changes_reaction(self):
        author = self.make_user("Legacy Reaction Author")
        member = self.make_user("Legacy Reaction Member")
        post = self.make_post(author)
        db.session.add_all(
            [
                PostReaction(post_id=post.id, user_id=member.id, reaction_type="like"),
                PostReaction(post_id=post.id, user_id=member.id, reaction_type="support"),
            ]
        )
        db.session.commit()
        client = self.client_as(member)
        token = self.csrf_token(client)

        self.assertEqual(
            2,
            db.session.scalar(
                select(func.count(PostReaction.id)).where(
                    PostReaction.post_id == post.id,
                    PostReaction.user_id == member.id,
                )
            ),
        )
        response = client.post(
            f"/api/v1/feed/posts/{post.id}/reactions",
            json={"reaction_type": "celebrate"},
            headers={"X-CSRFToken": token},
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual("celebrate", response.get_json()["post"]["current_reaction"])
        self.assertEqual(
            ["celebrate"],
            db.session.scalars(
                select(PostReaction.reaction_type).where(
                    PostReaction.post_id == post.id,
                    PostReaction.user_id == member.id,
                )
            ).all(),
        )

    def test_reaction_api_requires_authentication_and_csrf(self):
        author = self.make_user("Protected Reaction Author")
        post = self.make_post(author)
        anonymous = self.app.test_client()

        unauthenticated = anonymous.post(
            f"/api/v1/feed/posts/{post.id}/reactions",
            json={"reaction_type": "like"},
        )
        self.assertIn(unauthenticated.status_code, (302, 401))

        client = self.client_as(self.make_user("Protected Reaction Member"))
        missing_csrf = client.post(
            f"/api/v1/feed/posts/{post.id}/reactions",
            json={"reaction_type": "like"},
        )
        self.assertEqual(400, missing_csrf.status_code)

    def test_comment_api_updates_counts_and_keeps_author_permissions(self):
        author = self.make_user("Comment Author")
        member = self.make_user("Comment Member")
        other_member = self.make_user("Other Member")
        post = self.make_post(author)
        client = self.client_as(member)
        token = self.csrf_token(client)
        url = f"/api/v1/feed/posts/{post.id}/comments"

        created = client.post(
            url,
            json={"content": "A visible comment"},
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(201, created.status_code)
        self.assertEqual(1, created.get_json()["post"]["comment_count"])
        comment_id = created.get_json()["comment"]["id"]

        listed = client.get(url)
        self.assertEqual("A visible comment", listed.get_json()["comments"][0]["content"])

        other_client = self.client_as(other_member)
        other_token = self.csrf_token(other_client)
        unauthorized = other_client.patch(
            f"/api/v1/feed/comments/{comment_id}",
            json={"content": "Not allowed"},
            headers={"X-CSRFToken": other_token},
        )
        self.assertEqual(404, unauthorized.status_code)

        updated = client.patch(
            f"/api/v1/feed/comments/{comment_id}",
            json={"content": "Edited comment"},
            headers={"X-CSRFToken": token},
        )
        self.assertEqual("Edited comment", updated.get_json()["comment"]["content"])

        deleted = client.delete(
            f"/api/v1/feed/comments/{comment_id}",
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(200, deleted.status_code)
        self.assertEqual(0, deleted.get_json()["post"]["comment_count"])
        self.assertIsNotNone(db.session.get(Comment, comment_id).deleted_at)

    def test_repost_is_unique_and_returns_current_counts(self):
        author = self.make_user("Repost Author")
        member = self.make_user("Repost Member")
        post = self.make_post(author)
        client = self.client_as(member)
        token = self.csrf_token(client)
        url = f"/api/v1/feed/posts/{post.id}/reposts"

        first = client.post(
            url,
            json={"comment": "Worth sharing"},
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(201, first.status_code)
        self.assertEqual(1, first.get_json()["post"]["repost_count"])
        self.assertTrue(first.get_json()["post"]["current_reposted"])

        duplicate = client.post(
            url,
            json={"comment": ""},
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(409, duplicate.status_code)
        self.assertEqual(
            1,
            db.session.scalar(
                select(func.count(Repost.id)).where(
                    Repost.user_id == member.id,
                    Repost.original_post_id == post.id,
                )
            ),
        )

    def test_post_send_uses_private_messaging_and_message_idempotency(self):
        sender = self.make_user("Post Sender")
        recipient = self.make_user("Post Recipient")
        outsider = self.make_user("Post Message Outsider")
        post = self.make_post(sender)
        client = self.client_as(sender)
        token = self.csrf_token(client)

        started = client.post(
            "/api/v1/messages/conversations",
            json={"participant_id": recipient.id},
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(201, started.status_code)
        conversation_id = started.get_json()["conversation"]["id"]
        body = f"An optional note\n\nShared a post by {sender.full_name}: http://localhost/feed/posts/{post.id}/comments"
        send_url = f"/api/v1/messages/conversations/{conversation_id}/messages"
        send_data = {"body": body, "client_message_id": "post-share-message-1"}
        sent = client.post(
            send_url,
            json=send_data,
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(201, sent.status_code)
        repeated = client.post(
            send_url,
            json=send_data,
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(200, repeated.status_code)
        self.assertEqual(sent.get_json()["message"]["id"], repeated.get_json()["message"]["id"])
        self.assertEqual(
            1,
            db.session.scalar(
                select(func.count(Message.id)).where(
                    Message.conversation_id == conversation_id,
                    Message.sender_id == sender.id,
                    Message.client_message_id == "post-share-message-1",
                )
            ),
        )

        outsider_client = self.client_as(outsider)
        self.assertNotEqual(
            200,
            outsider_client.get(
                f"/api/v1/messages/conversations/{conversation_id}/messages"
            ).status_code,
        )


if __name__ == "__main__":
    unittest.main()
