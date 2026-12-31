import re
from dataclasses import dataclass
from datetime import datetime, timezone
from math import ceil

from flask import current_app
from sqlalchemy import case, exists, func, not_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased, joinedload

from app.extensions import db
from app.models.communication import (
    Conversation,
    ConversationParticipant,
    Message,
    MessageHide,
)
from app.models.identity import User
from app.models.networking import UserBlock
from app.services.activity_service import (
    RateLimitExceeded,
    consume_rate_limit,
    record_activity,
)
from app.services.notification_service import notify


MESSAGE_MAX_LENGTH = 5000
_CLIENT_MESSAGE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


class MessageError(ValueError):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@dataclass
class ConversationSummary:
    conversation: Conversation
    other_user: User
    last_message: str | None
    last_message_at: datetime | None
    unread_count: int
    archived: bool


@dataclass
class ConversationPage:
    items: list
    page: int
    pages: int
    total: int
    has_prev: bool
    has_next: bool
    prev_num: int | None
    next_num: int | None


def _require_active_user(user):
    if user is None or not user.is_active:
        raise MessageError("ACCOUNT_UNAVAILABLE", "An active account is required.", 403)


def _participant_state(user_id, conversation_id):
    return db.session.scalar(
        select(ConversationParticipant).where(
            ConversationParticipant.user_id == user_id,
            ConversationParticipant.conversation_id == conversation_id,
        )
    )


def _other_participant_id(conversation, user_id):
    if conversation.participant_low_id == user_id:
        return conversation.participant_high_id
    if conversation.participant_high_id == user_id:
        return conversation.participant_low_id
    return None


def _ensure_unblocked(first_user_id, second_user_id):
    blocked = db.session.scalar(
        select(UserBlock.id)
        .where(
            or_(
                (UserBlock.blocker_id == first_user_id)
                & (UserBlock.blocked_id == second_user_id),
                (UserBlock.blocker_id == second_user_id)
                & (UserBlock.blocked_id == first_user_id),
            )
        )
        .limit(1)
    )
    if blocked is not None:
        raise MessageError(
            "MESSAGING_UNAVAILABLE",
            "Messaging is unavailable for this conversation.",
            403,
        )


def _rate_limit(user, action, config_key, fallback):
    try:
        consume_rate_limit(
            user,
            action,
            current_app.config.get(config_key, fallback),
            3600,
        )
    except RateLimitExceeded as error:
        raise MessageError("RATE_LIMITED", str(error), 429) from error


def get_conversation(user, conversation_id):
    _require_active_user(user)
    conversation = db.session.scalar(
        select(Conversation)
        .join(
            ConversationParticipant,
            ConversationParticipant.conversation_id == Conversation.id,
        )
        .where(
            Conversation.id == conversation_id,
            ConversationParticipant.user_id == user.id,
        )
    )
    if conversation is None:
        raise MessageError(
            "CONVERSATION_NOT_FOUND",
            "Conversation not found.",
            404,
        )
    _ensure_unblocked(
        user.id,
        _other_participant_id(conversation, user.id),
    )
    return conversation


def get_or_create_conversation(user, other_user_id):
    _require_active_user(user)
    if user.id == other_user_id:
        raise MessageError("SELF_CONVERSATION", "You cannot message yourself.")
    other = db.session.scalar(
        select(User).where(
            User.id == other_user_id,
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        )
    )
    if other is None:
        raise MessageError("USER_NOT_FOUND", "Professional not found.", 404)
    _ensure_unblocked(user.id, other.id)

    low_id, high_id = sorted((user.id, other.id))
    conversation = db.session.scalar(
        select(Conversation).where(
            Conversation.participant_low_id == low_id,
            Conversation.participant_high_id == high_id,
        )
    )
    if conversation is not None:
        state = _participant_state(user.id, conversation.id)
        if state is not None:
            state.archived_at = None
            db.session.commit()
        return conversation, False

    _rate_limit(
        user,
        "conversation_start",
        "RATE_LIMIT_CONVERSATION_STARTS",
        15,
    )
    conversation = Conversation(
        participant_low_id=low_id,
        participant_high_id=high_id,
    )
    db.session.add(conversation)
    try:
        db.session.flush()
        db.session.add_all(
            [
                ConversationParticipant(
                    conversation_id=conversation.id,
                    user_id=low_id,
                ),
                ConversationParticipant(
                    conversation_id=conversation.id,
                    user_id=high_id,
                ),
            ]
        )
        record_activity(
            user.id,
            "conversation_started",
            "conversation",
            conversation.id,
        )
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        conversation = db.session.scalar(
            select(Conversation).where(
                Conversation.participant_low_id == low_id,
                Conversation.participant_high_id == high_id,
            )
        )
        if conversation is None:
            raise MessageError(
                "CONVERSATION_CREATE_FAILED",
                "The conversation could not be created.",
                409,
            ) from error
        return conversation, False
    return conversation, True


def _conversation_page_query(user, archived):
    state = aliased(ConversationParticipant)
    other_user = aliased(User)
    other_id = case(
        (
            Conversation.participant_low_id == user.id,
            Conversation.participant_high_id,
        ),
        else_=Conversation.participant_low_id,
    )
    hidden_preview = exists(
        select(MessageHide.id).where(
            MessageHide.message_id == Message.id,
            MessageHide.user_id == user.id,
        )
    )
    preview = (
        select(Message.body)
        .where(
            Message.conversation_id == Conversation.id,
            not_(hidden_preview),
        )
        .order_by(Message.id.desc())
        .limit(1)
        .correlate(Conversation)
        .scalar_subquery()
    )
    preview_at = (
        select(Message.created_at)
        .where(
            Message.conversation_id == Conversation.id,
            not_(hidden_preview),
        )
        .order_by(Message.id.desc())
        .limit(1)
        .correlate(Conversation)
        .scalar_subquery()
    )
    hidden_unread = exists(
        select(MessageHide.id).where(
            MessageHide.message_id == Message.id,
            MessageHide.user_id == user.id,
        )
    )
    unread_count = (
        select(func.count(Message.id))
        .where(
            Message.conversation_id == Conversation.id,
            Message.sender_id == other_id,
            Message.id > func.coalesce(state.last_read_message_id, 0),
            not_(hidden_unread),
        )
        .correlate(Conversation, state)
        .scalar_subquery()
    ).label("unread_count")
    blocked = exists(
        select(UserBlock.id).where(
            or_(
                (UserBlock.blocker_id == user.id)
                & (UserBlock.blocked_id == other_id),
                (UserBlock.blocker_id == other_id)
                & (UserBlock.blocked_id == user.id),
            )
        )
    )
    return (
        select(Conversation, other_user, preview, preview_at, unread_count)
        .join(
            state,
            state.conversation_id == Conversation.id,
        )
        .join(other_user, other_user.id == other_id)
        .where(
            state.user_id == user.id,
            state.archived_at.is_not(None) if archived else state.archived_at.is_(None),
            not_(blocked),
        )
    )


def list_conversations(user, page=1, per_page=20, archived=False):
    _require_active_user(user)
    try:
        page = max(1, int(page))
        per_page = max(1, min(50, int(per_page)))
    except (TypeError, ValueError) as error:
        raise MessageError("INVALID_PAGINATION", "Page values must be positive integers.") from error
    page_query = _conversation_page_query(user, archived)
    total = db.session.scalar(
        select(func.count()).select_from(page_query.order_by(None).subquery())
    ) or 0
    rows = db.session.execute(
        page_query.order_by(
            func.coalesce(Conversation.last_message_at, Conversation.created_at).desc(),
            Conversation.id.desc(),
        )
        .offset((page - 1) * per_page)
        .limit(per_page)
    ).all()
    pages = ceil(total / per_page) if total else 0
    items = [
        ConversationSummary(
            conversation=row[0],
            other_user=row[1],
            last_message=row[2],
            last_message_at=row[3],
            unread_count=row[4] or 0,
            archived=archived,
        )
        for row in rows
    ]
    return ConversationPage(
        items=items,
        page=page,
        pages=pages,
        total=total,
        has_prev=page > 1,
        has_next=page < pages,
        prev_num=page - 1 if page > 1 else None,
        next_num=page + 1 if page < pages else None,
    )


def unread_message_count(user):
    _require_active_user(user)
    active_conversations = _conversation_page_query(user, archived=False).subquery(
        "active_conversations"
    )
    unread_total = db.session.scalar(
        select(func.coalesce(func.sum(active_conversations.c.unread_count), 0))
    )
    return int(unread_total or 0)


def _validate_message(body, client_message_id):
    if not isinstance(body, str):
        raise MessageError("INVALID_MESSAGE", "Message text is required.")
    body = body.strip()
    if not body:
        raise MessageError("EMPTY_MESSAGE", "Write a message before sending.")
    if len(body) > MESSAGE_MAX_LENGTH:
        raise MessageError(
            "MESSAGE_TOO_LONG",
            f"Messages must be {MESSAGE_MAX_LENGTH} characters or fewer.",
        )
    if client_message_id is not None:
        if (
            not isinstance(client_message_id, str)
            or _CLIENT_MESSAGE_ID.fullmatch(client_message_id) is None
        ):
            raise MessageError(
                "INVALID_CLIENT_MESSAGE_ID",
                "Client message IDs must be 1-64 letters, numbers, dots, underscores, colons or hyphens.",
            )
    return body


def send_message(user, conversation_id, body, client_message_id=None):
    conversation = get_conversation(user, conversation_id)
    body = _validate_message(body, client_message_id)
    if client_message_id is not None:
        existing = db.session.scalar(
            select(Message).where(
                Message.conversation_id == conversation.id,
                Message.sender_id == user.id,
                Message.client_message_id == client_message_id,
            )
        )
        if existing is not None:
            if existing.body != body:
                raise MessageError(
                    "IDEMPOTENCY_CONFLICT",
                    "This client message ID was already used for another message.",
                    409,
                )
            return existing, False

    _rate_limit(user, "message_send", "RATE_LIMIT_MESSAGES", 30)
    message = Message(
        conversation_id=conversation.id,
        sender_id=user.id,
        body=body,
        client_message_id=client_message_id,
    )
    now = datetime.now(timezone.utc)
    try:
        db.session.add(message)
        db.session.flush()
        conversation.last_message_at = now
        for participant in db.session.scalars(
            select(ConversationParticipant).where(
                ConversationParticipant.conversation_id == conversation.id,
            )
        ):
            participant.archived_at = None
        other_user_id = _other_participant_id(conversation, user.id)
        notify(
            other_user_id,
            user.id,
            "message_received",
            "conversation",
            conversation.id,
            "You received a new message.",
            dedupe_key=f"message:{message.id}:recipient:{other_user_id}",
        )
        record_activity(
            user.id,
            "message_sent",
            "conversation",
            conversation.id,
        )
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        if client_message_id is not None:
            existing = db.session.scalar(
                select(Message).where(
                    Message.conversation_id == conversation_id,
                    Message.sender_id == user.id,
                    Message.client_message_id == client_message_id,
                )
            )
            if existing is not None and existing.body == body:
                return existing, False
            if existing is not None:
                raise MessageError(
                    "IDEMPOTENCY_CONFLICT",
                    "This client message ID was already used for another message.",
                    409,
                ) from error
        raise MessageError("MESSAGE_NOT_SAVED", "The message could not be saved.", 409) from error
    return message, True


def list_messages(user, conversation_id, page=1, per_page=30):
    conversation = get_conversation(user, conversation_id)
    try:
        page = max(1, int(page))
        per_page = max(1, min(100, int(per_page)))
    except (TypeError, ValueError) as error:
        raise MessageError("INVALID_PAGINATION", "Page values must be positive integers.") from error
    hidden = exists(
        select(MessageHide.id).where(
            MessageHide.message_id == Message.id,
            MessageHide.user_id == user.id,
        )
    )
    results = db.paginate(
        select(Message)
        .options(joinedload(Message.sender))
        .where(
            Message.conversation_id == conversation.id,
            not_(hidden),
        )
        .order_by(Message.id.desc()),
        page=page,
        per_page=per_page,
        max_per_page=100,
        error_out=False,
    )
    results.items.reverse()
    return results


def mark_conversation_read(user, conversation_id):
    conversation = get_conversation(user, conversation_id)
    state = _participant_state(user.id, conversation.id)
    latest_id = db.session.scalar(
        select(func.max(Message.id)).where(Message.conversation_id == conversation.id)
    )
    if latest_id is not None and (
        state.last_read_message_id is None or latest_id > state.last_read_message_id
    ):
        state.last_read_message_id = latest_id
        record_activity(user.id, "conversation_marked_read", "conversation", conversation.id)
        db.session.commit()
    return state.last_read_message_id


def set_conversation_archived(user, conversation_id, archived=True):
    conversation = get_conversation(user, conversation_id)
    state = _participant_state(user.id, conversation.id)
    state.archived_at = datetime.now(timezone.utc) if archived else None
    record_activity(
        user.id,
        "conversation_archived" if archived else "conversation_restored",
        "conversation",
        conversation.id,
    )
    db.session.commit()
    return state.archived_at is not None


def hide_message(user, conversation_id, message_id):
    conversation = get_conversation(user, conversation_id)
    message = db.session.scalar(
        select(Message).where(
            Message.id == message_id,
            Message.conversation_id == conversation.id,
        )
    )
    if message is None:
        raise MessageError("MESSAGE_NOT_FOUND", "Message not found.", 404)
    hidden = db.session.scalar(
        select(MessageHide.id).where(
            MessageHide.message_id == message.id,
            MessageHide.user_id == user.id,
        )
    )
    if hidden is None:
        db.session.add(MessageHide(message_id=message.id, user_id=user.id))
        record_activity(user.id, "message_hidden", "message", message.id)
        db.session.commit()
    return message


def message_summaries(messages, viewer_id):
    if not messages:
        return []
    conversation_id = messages[0].conversation_id
    states = {
        state.user_id: state
        for state in db.session.scalars(
            select(ConversationParticipant).where(
                ConversationParticipant.conversation_id == conversation_id,
            )
        )
    }
    other_id = next(
        (user_id for user_id in states if user_id != viewer_id),
        None,
    )
    viewer_state = states.get(viewer_id)
    recipient_state = states.get(other_id)
    summaries = []
    for message in messages:
        is_read = (
            recipient_state is not None
            and recipient_state.last_read_message_id is not None
            and recipient_state.last_read_message_id >= message.id
            if message.sender_id == viewer_id
            else viewer_state is not None
            and viewer_state.last_read_message_id is not None
            and viewer_state.last_read_message_id >= message.id
        )
        sender = message.sender
        summaries.append(
            {
                "id": message.id,
                "sender": {"id": sender.id, "full_name": sender.full_name},
                "body": message.body,
                "sent_at": message.created_at.isoformat() if message.created_at else None,
                "is_mine": message.sender_id == viewer_id,
                "read": is_read,
            }
        )
    return summaries


def message_summary(message, viewer_id):
    return message_summaries([message], viewer_id)[0]


def conversation_summary(item):
    return {
        "id": item.conversation.id,
        "participant": {
            "id": item.other_user.id,
            "full_name": item.other_user.full_name,
        },
        "last_message": item.last_message,
        "last_message_at": (
            item.last_message_at.isoformat() if item.last_message_at else None
        ),
        "unread_count": item.unread_count,
        "archived": item.archived,
    }