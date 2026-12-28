from flask import current_app
from sqlalchemy import and_, exists, not_, or_, select
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.identity import User
from app.models.networking import Connection, ConnectionRequest, Following, UserBlock
from app.services.activity_service import (
    RateLimitExceeded,
    consume_rate_limit,
    record_activity,
)
from app.services.notification_service import notify


class NetworkError(ValueError):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _require_active_user(user):
    if user is None or not user.is_active:
        raise NetworkError("ACCOUNT_UNAVAILABLE", "An active account is required.", 403)


def _active_target(user_id):
    user = db.session.scalar(
        select(User).where(
            User.id == user_id,
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        )
    )
    if user is None:
        raise NetworkError("USER_NOT_FOUND", "Professional not found.", 404)
    return user


def is_blocked_between(first_user_id, second_user_id):
    if first_user_id == second_user_id:
        return False
    return db.session.scalar(
        select(UserBlock.id).where(
            or_(
                (UserBlock.blocker_id == first_user_id)
                & (UserBlock.blocked_id == second_user_id),
                (UserBlock.blocker_id == second_user_id)
                & (UserBlock.blocked_id == first_user_id),
            )
        ).limit(1)
    ) is not None


def _pair(first_id, second_id):
    return (first_id, second_id) if first_id < second_id else (second_id, first_id)


def are_connected(first_user_id, second_user_id):
    low_id, high_id = _pair(first_user_id, second_user_id)
    return db.session.scalar(
        select(Connection.id).where(
            Connection.user_low_id == low_id,
            Connection.user_high_id == high_id,
        ).limit(1)
    ) is not None


def _rate(actor, config_key, fallback, window_seconds, action):
    try:
        limit = current_app.config.get(config_key, fallback)
        consume_rate_limit(actor, action, limit, window_seconds)
    except RateLimitExceeded as error:
        raise NetworkError("RATE_LIMITED", str(error), 429) from error


def send_connection_request(requester, recipient_id):
    _require_active_user(requester)
    _rate(requester, "RATE_LIMIT_CONNECTION_REQUEST", 20, 3600, "connection_request")
    if requester.id == recipient_id:
        raise NetworkError("SELF_CONNECTION", "You cannot connect with yourself.")
    recipient = _active_target(recipient_id)
    if is_blocked_between(requester.id, recipient.id):
        raise NetworkError("USER_BLOCKED", "Connection requests are unavailable.", 403)
    if are_connected(requester.id, recipient.id):
        raise NetworkError("ALREADY_CONNECTED", "You are already connected.", 409)
    low_id, high_id = _pair(requester.id, recipient.id)
    pending = db.session.scalar(
        select(ConnectionRequest).where(
            ConnectionRequest.pair_low_id == low_id,
            ConnectionRequest.pair_high_id == high_id,
            ConnectionRequest.status == "pending",
        )
    )
    if pending is not None:
        raise NetworkError("REQUEST_PENDING", "A connection request is already pending.", 409)

    request_record = ConnectionRequest(
        requester_id=requester.id,
        recipient_id=recipient.id,
        pair_low_id=low_id,
        pair_high_id=high_id,
        status="pending",
    )
    db.session.add(request_record)
    try:
        db.session.flush()
        notify(
            recipient.id,
            requester.id,
            "connection_request",
            "connection_request",
            request_record.id,
            f"{requester.full_name} sent you a connection request.",
            dedupe_key=f"connection-request:{request_record.id}:recipient:{recipient.id}",
        )
        record_activity(
            requester.id,
            "connection_request_sent",
            "connection_request",
            request_record.id,
        )
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise NetworkError("REQUEST_PENDING", "A connection request is already pending.", 409) from error
    return request_record


def _get_pending_request(user_id, request_id, recipient=False):
    field = ConnectionRequest.recipient_id if recipient else ConnectionRequest.requester_id
    request_record = db.session.scalar(
        select(ConnectionRequest).where(
            ConnectionRequest.id == request_id,
            field == user_id,
            ConnectionRequest.status == "pending",
        )
    )
    if request_record is None:
        raise NetworkError("REQUEST_NOT_FOUND", "Pending connection request not found.", 404)
    return request_record


def accept_connection_request(recipient, request_id):
    _require_active_user(recipient)
    request_record = _get_pending_request(recipient.id, request_id, recipient=True)
    if is_blocked_between(request_record.requester_id, recipient.id):
        raise NetworkError("USER_BLOCKED", "This connection request cannot be accepted.", 403)
    low_id, high_id = _pair(request_record.requester_id, recipient.id)
    request_record.status = "accepted"
    connection = Connection(user_low_id=low_id, user_high_id=high_id)
    db.session.add(connection)
    try:
        db.session.flush()
        notify(
            request_record.requester_id,
            recipient.id,
            "connection_accepted",
            "connection",
            connection.id,
            f"{recipient.full_name} accepted your connection request.",
            dedupe_key=f"connection-accepted:{request_record.id}:recipient:{request_record.requester_id}",
        )
        record_activity(
            recipient.id,
            "connection_request_accepted",
            "connection_request",
            request_record.id,
        )
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise NetworkError("ALREADY_CONNECTED", "This connection already exists.", 409) from error
    return request_record


def reject_connection_request(recipient, request_id):
    _require_active_user(recipient)
    request_record = _get_pending_request(recipient.id, request_id, recipient=True)
    request_record.status = "rejected"
    notify(
        request_record.requester_id,
        recipient.id,
        "connection_rejected",
        "connection_request",
        request_record.id,
        f"{recipient.full_name} declined your connection request.",
        dedupe_key=f"connection-rejected:{request_record.id}:recipient:{request_record.requester_id}",
    )
    record_activity(recipient.id, "connection_request_rejected", "connection_request", request_record.id)
    db.session.commit()
    return request_record


def withdraw_connection_request(requester, request_id):
    _require_active_user(requester)
    request_record = _get_pending_request(requester.id, request_id)
    request_record.status = "withdrawn"
    record_activity(requester.id, "connection_request_withdrawn", "connection_request", request_record.id)
    db.session.commit()
    return request_record


def remove_connection(user, other_user_id):
    _require_active_user(user)
    other = _active_target(other_user_id)
    low_id, high_id = _pair(user.id, other_user_id)
    connection = db.session.scalar(
        select(Connection).where(
            Connection.user_low_id == low_id,
            Connection.user_high_id == high_id,
        )
    )
    if connection is None:
        raise NetworkError("CONNECTION_NOT_FOUND", "Connection not found.", 404)
    db.session.delete(connection)
    notify(
        other.id,
        user.id,
        "connection_removed",
        "user",
        user.id,
        f"{user.full_name} removed the connection.",
        dedupe_key=f"connection-removed:{connection.id}:recipient:{other.id}",
    )
    record_activity(user.id, "connection_removed", "user", other_user_id)
    db.session.commit()


def follow_user(follower, followed_id):
    _require_active_user(follower)
    _rate(follower, "RATE_LIMIT_FOLLOW", 60, 3600, "follow")
    if follower.id == followed_id:
        raise NetworkError("SELF_FOLLOW", "You cannot follow yourself.")
    followed = _active_target(followed_id)
    if is_blocked_between(follower.id, followed.id):
        raise NetworkError("USER_BLOCKED", "Following is unavailable.", 403)
    relationship = Following(follower_id=follower.id, followed_id=followed.id)
    db.session.add(relationship)
    try:
        db.session.flush()
        notify(
            followed.id,
            follower.id,
            "new_follower",
            "user",
            follower.id,
            f"{follower.full_name} started following you.",
            dedupe_key=f"new-follower:{relationship.id}:recipient:{followed.id}",
        )
        record_activity(follower.id, "user_followed", "user", followed.id)
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise NetworkError("ALREADY_FOLLOWING", "You already follow this professional.", 409) from error
    return relationship


def unfollow_user(follower, followed_id):
    _require_active_user(follower)
    relationship = db.session.scalar(
        select(Following).where(
            Following.follower_id == follower.id,
            Following.followed_id == followed_id,
        )
    )
    if relationship is None:
        raise NetworkError("FOLLOW_NOT_FOUND", "Follow relationship not found.", 404)
    db.session.delete(relationship)
    record_activity(follower.id, "user_unfollowed", "user", followed_id)
    db.session.commit()


def block_user(blocker, blocked_id):
    _require_active_user(blocker)
    if blocker.id == blocked_id:
        raise NetworkError("SELF_BLOCK", "You cannot block yourself.")
    blocked = _active_target(blocked_id)
    relationship = UserBlock(blocker_id=blocker.id, blocked_id=blocked.id)
    db.session.add(relationship)
    try:
        db.session.flush()
        low_id, high_id = _pair(blocker.id, blocked.id)
        connection = db.session.scalar(
            select(Connection).where(
                Connection.user_low_id == low_id,
                Connection.user_high_id == high_id,
            )
        )
        if connection is not None:
            db.session.delete(connection)
        db.session.execute(
            db.delete(Following).where(
                or_(
                    (Following.follower_id == blocker.id)
                    & (Following.followed_id == blocked.id),
                    (Following.follower_id == blocked.id)
                    & (Following.followed_id == blocker.id),
                )
            )
        )
        pending = db.session.scalars(
            select(ConnectionRequest).where(
                ConnectionRequest.pair_low_id == low_id,
                ConnectionRequest.pair_high_id == high_id,
                ConnectionRequest.status == "pending",
            )
        ).all()
        for request_record in pending:
            request_record.status = (
                "withdrawn" if request_record.requester_id == blocker.id else "rejected"
            )
        record_activity(blocker.id, "user_blocked", "user", blocked.id)
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise NetworkError("ALREADY_BLOCKED", "This professional is already blocked.", 409) from error
    return relationship


def unblock_user(blocker, blocked_id):
    _require_active_user(blocker)
    relationship = db.session.scalar(
        select(UserBlock).where(
            UserBlock.blocker_id == blocker.id,
            UserBlock.blocked_id == blocked_id,
        )
    )
    if relationship is None:
        raise NetworkError("BLOCK_NOT_FOUND", "Block relationship not found.", 404)
    db.session.delete(relationship)
    record_activity(blocker.id, "user_unblocked", "user", blocked_id)
    db.session.commit()


def _user_query(user_id):
    return select(User).where(
        User.id == user_id,
        User.account_active.is_(True),
        User.email_verified_at.is_not(None),
        User.suspended_at.is_(None),
    )


def _visible_user_clause(viewer_id):
    conditions = [
        User.account_active.is_(True),
        User.email_verified_at.is_not(None),
        User.suspended_at.is_(None),
    ]
    if viewer_id is not None:
        blocked = exists(
            select(UserBlock.id).where(
                or_(
                    and_(UserBlock.blocker_id == viewer_id, UserBlock.blocked_id == User.id),
                    and_(UserBlock.blocker_id == User.id, UserBlock.blocked_id == viewer_id),
                )
            )
        )
        conditions.append(not_(blocked))
    return conditions


def list_connections(user, page=1, per_page=20):
    query = select(User).join(
        Connection,
        or_(
            (Connection.user_low_id == user.id) & (Connection.user_high_id == User.id),
            (Connection.user_high_id == user.id) & (Connection.user_low_id == User.id),
        ),
    ).where(User.id != user.id, *_visible_user_clause(user.id))
    return db.paginate(
        query.order_by(User.full_name, User.id),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def connection_dates(user, other_user_ids):
    _require_active_user(user)
    other_user_ids = set(other_user_ids)
    if not other_user_ids:
        return {}

    rows = db.session.execute(
        select(
            Connection.user_low_id,
            Connection.user_high_id,
            Connection.created_at,
        ).where(
            or_(
                and_(
                    Connection.user_low_id == user.id,
                    Connection.user_high_id.in_(other_user_ids),
                ),
                and_(
                    Connection.user_high_id == user.id,
                    Connection.user_low_id.in_(other_user_ids),
                ),
            )
        )
    ).all()
    return {
        row.user_high_id if row.user_low_id == user.id else row.user_low_id: row.created_at
        for row in rows
    }


def list_followers(user_id, page=1, per_page=20, viewer_id=None):
    query = select(User).join(Following, Following.follower_id == User.id).where(
        Following.followed_id == user_id,
        *_visible_user_clause(viewer_id),
    )
    return db.paginate(
        query.order_by(User.full_name, User.id),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def list_following(user_id, page=1, per_page=20, viewer_id=None):
    query = select(User).join(Following, Following.followed_id == User.id).where(
        Following.follower_id == user_id,
        *_visible_user_clause(viewer_id),
    )
    return db.paginate(
        query.order_by(User.full_name, User.id),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def network_relationship_summaries(viewer_id, other_user_ids):
    other_user_ids = set(other_user_ids)
    if viewer_id is None or not other_user_ids:
        return {
            user_id: {
                "is_following": False,
                "is_connected": False,
                "request_pending": False,
                "pending_request_id": None,
                "pending_request_is_incoming": False,
            }
            for user_id in other_user_ids
        }

    following_ids = set(
        db.session.scalars(
            select(Following.followed_id).where(
                Following.follower_id == viewer_id,
                Following.followed_id.in_(other_user_ids),
            )
        ).all()
    )
    connections = db.session.scalars(
        select(Connection).where(
            or_(
                and_(
                    Connection.user_low_id == viewer_id,
                    Connection.user_high_id.in_(other_user_ids),
                ),
                and_(
                    Connection.user_high_id == viewer_id,
                    Connection.user_low_id.in_(other_user_ids),
                ),
            )
        )
    ).all()
    connected_ids = {
        connection.user_high_id
        if connection.user_low_id == viewer_id
        else connection.user_low_id
        for connection in connections
    }
    pending_requests = db.session.scalars(
        select(ConnectionRequest).where(
            ConnectionRequest.status == "pending",
            or_(
                and_(
                    ConnectionRequest.requester_id == viewer_id,
                    ConnectionRequest.recipient_id.in_(other_user_ids),
                ),
                and_(
                    ConnectionRequest.recipient_id == viewer_id,
                    ConnectionRequest.requester_id.in_(other_user_ids),
                ),
            ),
        )
    ).all()
    requests_by_user_id = {
        item.recipient_id
        if item.requester_id == viewer_id
        else item.requester_id: item
        for item in pending_requests
    }

    return {
        user_id: {
            "is_following": user_id in following_ids,
            "is_connected": user_id in connected_ids,
            "request_pending": user_id in requests_by_user_id,
            "pending_request_id": (
                requests_by_user_id[user_id].id
                if user_id in requests_by_user_id
                else None
            ),
            "pending_request_is_incoming": (
                requests_by_user_id[user_id].recipient_id == viewer_id
                if user_id in requests_by_user_id
                else False
            ),
        }
        for user_id in other_user_ids
    }


def list_connection_requests(user, incoming, page=1, per_page=20):
    column = ConnectionRequest.recipient_id if incoming else ConnectionRequest.requester_id
    query = select(ConnectionRequest).where(
        column == user.id,
        ConnectionRequest.status == "pending",
    )
    return db.paginate(
        query.order_by(ConnectionRequest.created_at.desc(), ConnectionRequest.id.desc()),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def user_summary(user):
    profile = user.professional_profile
    public_profile = profile is not None and profile.visibility == "public"
    location = None
    if public_profile and profile.show_location:
        location = (
            profile.locality.name
            if profile.locality
            else profile.district.name
            if profile.district
            else profile.region.name
            if profile.region
            else profile.country_code
        )
    return {
        "id": user.id,
        "full_name": user.full_name,
        "headline": profile.headline if public_profile else None,
        "location": location,
        "profile_url": f"/professionals/{user.id}",
    }
