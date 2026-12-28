from datetime import datetime, timezone

from flask import current_app
from sqlalchemy import func, select

from app.extensions import db
from app.models.communication import Notification, NotificationPreference
from app.services.email_service import email_delivery_is_available, queue_email


NOTIFICATION_CATEGORIES = (
    "networking",
    "feed",
    "recruitment",
    "messages",
    "organizations",
    "security",
    "system",
)
DEFAULT_PREFERENCES = {
    category: {"in_app": True, "email": False}
    for category in NOTIFICATION_CATEGORIES
}


def category_for_event(event_type):
    if event_type.startswith(("connection_", "new_follower")):
        return "networking"
    if event_type.startswith(
        ("post_", "comment_", "repost_", "moderation_", "report_")
    ):
        return "feed"
    if event_type.startswith(("job_", "application_")):
        return "recruitment"
    if event_type.startswith(("message_",)):
        return "messages"
    if event_type.startswith(("organization_",)):
        return "organizations"
    if event_type.startswith(("auth_", "password_", "email_")):
        return "security"
    return "system"


def _preference(user_id, category):
    return db.session.get(NotificationPreference, (user_id, category))


def _email_delivery_configured():
    return email_delivery_is_available()


def notify(
    recipient_id,
    actor_id,
    event_type,
    target_type,
    target_id,
    message,
    *,
    dedupe_key=None,
    administrator_id=None,
):
    if recipient_id is None or (
        actor_id is not None and recipient_id == actor_id
    ):
        return None
    if dedupe_key is not None:
        if not isinstance(dedupe_key, str) or not dedupe_key or len(dedupe_key) > 160:
            raise ValueError("Notification dedupe keys must contain 1 to 160 characters.")
        existing = db.session.scalar(
            select(Notification).where(Notification.dedupe_key == dedupe_key)
        )
        if existing is not None:
            return existing

    category = category_for_event(event_type)
    preference = _preference(recipient_id, category)
    in_app_enabled = preference.in_app_enabled if preference else True
    email_enabled = preference.email_enabled if preference else False
    if not in_app_enabled and not (email_enabled and _email_delivery_configured()):
        return None

    notification = Notification(
        recipient_id=recipient_id,
        actor_id=actor_id,
        administrator_id=administrator_id,
        event_type=event_type,
        category=category,
        target_type=target_type,
        target_id=target_id,
        message=str(message)[:240],
        dedupe_key=dedupe_key,
    )
    db.session.add(notification)

    if email_enabled and _email_delivery_configured():
        from app.models.identity import User

        recipient = db.session.get(User, recipient_id)
        if recipient is not None:
            db.session.flush([notification])
            base_url = current_app.config.get("PUBLIC_BASE_URL", "").rstrip("/")
            body = f"{notification.message}\n\nView notifications: {base_url}/notifications"
            queue_email(
                recipient.email,
                "Nkabom notification",
                body,
                user_id=recipient.id,
                dedupe_key=(
                    f"notification:{notification.id}"
                    if notification.id is not None
                    else None
                ),
            )
    return notification


def _disabled_in_app_categories(user_id):
    return select(NotificationPreference.category).where(
        NotificationPreference.user_id == user_id,
        NotificationPreference.in_app_enabled.is_(False),
    )


def list_notifications(user, page=1, per_page=20, unread_only=False):
    query = select(Notification).where(
        Notification.recipient_id == user.id,
        Notification.category.not_in(_disabled_in_app_categories(user.id)),
    )
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    return db.paginate(
        query.order_by(Notification.created_at.desc(), Notification.id.desc()),
        page=max(1, int(page)),
        per_page=max(1, min(50, int(per_page))),
        max_per_page=50,
        error_out=False,
    )


def unread_notification_count(user):
    return db.session.scalar(
        select(func.count(Notification.id)).where(
            Notification.recipient_id == user.id,
            Notification.read_at.is_(None),
            Notification.category.not_in(_disabled_in_app_categories(user.id)),
        )
    ) or 0


def mark_notification_read(user, notification_id):
    notification = db.session.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.recipient_id == user.id,
        )
    )
    if notification is None:
        return False
    if notification.read_at is None:
        notification.read_at = datetime.now(timezone.utc)
        db.session.commit()
    return True


def mark_all_notifications_read(user):
    now = datetime.now(timezone.utc)
    db.session.query(Notification).filter(
        Notification.recipient_id == user.id,
        Notification.read_at.is_(None),
    ).update({Notification.read_at: now}, synchronize_session=False)
    db.session.commit()
    return now


def get_notification_preferences(user):
    result = {
        category: values.copy()
        for category, values in DEFAULT_PREFERENCES.items()
    }
    for preference in db.session.scalars(
        select(NotificationPreference).where(
            NotificationPreference.user_id == user.id
        )
    ):
        result[preference.category] = {
            "in_app": preference.in_app_enabled,
            "email": preference.email_enabled,
        }
    return {
        "categories": result,
        "email_available": _email_delivery_configured(),
    }


def update_notification_preferences(user, updates):
    if not isinstance(updates, dict):
        raise ValueError("Preferences must be an object keyed by notification category.")
    validated = {}
    for category, values in updates.items():
        if category not in DEFAULT_PREFERENCES or not isinstance(values, dict):
            raise ValueError(f"Unsupported notification preference category: {category}.")
        if set(values) - {"in_app", "email"}:
            raise ValueError("Preferences may contain only in_app and email settings.")
        if any(not isinstance(value, bool) for value in values.values()):
            raise ValueError("Notification preference values must be booleans.")
        validated[category] = values
    for category, values in validated.items():
        preference = db.session.get(NotificationPreference, (user.id, category))
        if preference is None:
            preference = NotificationPreference(user_id=user.id, category=category)
            db.session.add(preference)
        if "in_app" in values:
            preference.in_app_enabled = values["in_app"]
        if "email" in values:
            preference.email_enabled = values["email"]
    db.session.commit()
    return get_notification_preferences(user)


def notification_link(notification, user):
    """Resolve a safe in-app destination only while the recipient may access it."""
    if notification.target_id is None:
        return None
    try:
        if notification.target_type == "conversation":
            from app.messaging.services import get_conversation

            get_conversation(user, notification.target_id)
            return f"/messages/{notification.target_id}"
        if notification.target_type == "application":
            from app.applications.services import get_application_access

            get_application_access(user, notification.target_id)
            return f"/applications/{notification.target_id}"
        if notification.target_type == "job":
            from app.jobs.services import get_managed_job, get_public_job

            try:
                get_public_job(notification.target_id)
                return f"/jobs/{notification.target_id}"
            except ValueError:
                job = get_managed_job(user, notification.target_id)
                return f"/organizations/{job.organization_id}/jobs"
        if notification.target_type == "connection_request":
            from app.models.networking import ConnectionRequest

            request_record = db.session.get(
                ConnectionRequest,
                notification.target_id,
            )
            if request_record is None or request_record.status != "pending":
                return None
            if user.id == request_record.recipient_id:
                return "/network/requests/incoming"
            if user.id == request_record.requester_id:
                return "/network/requests/outgoing"
            return None
        if notification.target_type == "connection":
            from app.models.networking import Connection

            connection = db.session.get(Connection, notification.target_id)
            if connection and user.id in {
                connection.user_low_id,
                connection.user_high_id,
            }:
                return "/network/connections"
            return None
        if notification.target_type == "user":
            from app.models.professional import ProfessionalProfile
            from app.network.services import is_blocked_between
            from app.models.identity import User

            person = db.session.get(User, notification.target_id)
            profile = (
                db.session.scalar(
                    select(ProfessionalProfile).where(
                        ProfessionalProfile.user_id == notification.target_id,
                        ProfessionalProfile.visibility == "public",
                    )
                )
                if person is not None
                else None
            )
            if (
                person is None
                or is_blocked_between(user.id, person.id)
                or profile is None
            ):
                return None
            return f"/professionals/{person.id}"
        if notification.target_type == "post":
            from app.feed.services import get_viewable_post

            get_viewable_post(notification.target_id, user.id)
            return "/feed"
        if notification.target_type == "comment":
            from app.feed.services import get_viewable_post
            from app.models.feed import Comment

            comment = db.session.get(Comment, notification.target_id)
            if comment is None or comment.deleted_at is not None:
                return None
            get_viewable_post(comment.post_id, user.id)
            return f"/feed/posts/{comment.post_id}/comments"
        if notification.target_type == "organization":
            from app.companies.services import get_organization, get_membership

            organization = get_organization(notification.target_id, user)
            if organization.visibility == "public":
                return f"/organizations/{organization.slug}"
            if get_membership(user.id, organization.id) is not None:
                return f"/organizations/{organization.id}/members"
        return None
    except (AttributeError, ValueError):
        return None


def notification_summary(notification, user):
    return {
        "id": notification.id,
        "event_type": notification.event_type,
        "category": notification.category,
        "target_type": notification.target_type,
        "target_id": notification.target_id,
        "message": notification.message,
        "read": notification.read_at is not None,
        "created_at": notification.created_at.isoformat() if notification.created_at else None,
        "href": notification_link(notification, user),
    }
