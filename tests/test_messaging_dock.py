import re
import unittest
from datetime import datetime, timezone

from flask import g

from app.extensions import db, login_manager
from app.messaging.services import get_or_create_conversation, send_message
from app.models.identity import User
from tests.postgres_test_support import (
    create_test_app,
    drop_test_schema,
    reset_test_schema,
)


class MessagingDockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_test_app({
            "SECRET_KEY": "messaging-dock-test-key",
            "SESSION_PROTECTION": None,
        })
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
            email=f"{name.casefold()}.{id(self)}@example.test",
            full_name=name,
            password_hash="unused",
            account_active=True,
            email_verified_at=datetime.now(timezone.utc),
        )
        db.session.add(user)
        db.session.flush()
        return user

    def client_as(self, user):
        db.session.commit()
        g.pop("_login_user", None)
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_user_id"] = user.get_id()
            session["_fresh"] = True
        return client

    def test_dock_is_rendered_only_for_an_authenticated_member(self):
        member = self.make_user("Dock Member")
        client = self.client_as(member)

        response = client.get("/messages")
        self.assertEqual(200, response.status_code)
        self.assertIn(b'data-message-dock', response.data)
        self.assertIn(b'data-conversations-url="/api/v1/messages/conversations"', response.data)

        anonymous = self.app.test_client()
        self.assertEqual(302, anonymous.get("/messages").status_code)
        self.assertEqual(
            302,
            anonymous.get("/api/v1/messages/conversations").status_code,
        )
        public_page = anonymous.get("/")
        self.assertEqual(200, public_page.status_code)
        self.assertNotIn(b'data-message-dock', public_page.data)

    def test_dock_api_reports_unread_count_and_existing_http_messaging(self):
        sender = self.make_user("Message Sender")
        recipient = self.make_user("Message Recipient")
        conversation, _ = get_or_create_conversation(sender, recipient.id)
        send_message(sender, conversation.id, "A real unread message", "dock-seed-1")
        recipient_client = self.client_as(recipient)

        inbox = recipient_client.get("/api/v1/messages/conversations")
        self.assertEqual(200, inbox.status_code)
        self.assertEqual(1, inbox.get_json()["unread_total"])
        self.assertEqual(1, inbox.get_json()["conversations"][0]["unread_count"])

        read = recipient_client.get(
            f"/api/v1/messages/conversations/{conversation.id}/messages"
        )
        self.assertEqual(200, read.status_code)
        self.assertEqual("A real unread message", read.get_json()["messages"][0]["body"])
        self.assertEqual(
            0,
            recipient_client.get("/api/v1/messages/conversations").get_json()["unread_total"],
        )

        dock_page = recipient_client.get("/messages")
        self.assertEqual(200, dock_page.status_code)
        csrf_match = re.search(
            rb'data-csrf-token="([^"]+)"',
            dock_page.data,
        )
        if csrf_match is None:
            self.fail("The authenticated messaging dock did not render a CSRF token.")
        csrf_token = csrf_match.group(1).decode()
        send_url = f"/api/v1/messages/conversations/{conversation.id}/messages"
        rejected = recipient_client.post(
            send_url,
            json={"body": "Missing CSRF token", "client_message_id": "dock-csrf-1"},
        )
        self.assertEqual(400, rejected.status_code)
        sent = recipient_client.post(
            send_url,
            json={"body": "Reply through the existing API", "client_message_id": "dock-reply-1"},
            headers={"X-CSRFToken": csrf_token},
        )
        self.assertEqual(201, sent.status_code, sent.get_data(as_text=True))
        sender_client = self.client_as(sender)
        sender_inbox = sender_client.get("/api/v1/messages/conversations").get_json()
        self.assertEqual(1, sender_inbox["unread_total"])
        self.assertEqual(
            "Reply through the existing API",
            sender_inbox["conversations"][0]["last_message"],
        )


if __name__ == "__main__":
    unittest.main()
