import secrets

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select

from app.extensions import db
from app.messaging import messaging_bp
from app.messaging.services import (
    MESSAGE_MAX_LENGTH,
    MessageError,
    conversation_summary,
    get_conversation,
    get_or_create_conversation,
    hide_message,
    list_conversations,
    list_messages,
    mark_conversation_read,
    message_summary,
    message_summaries,
    send_message,
    set_conversation_archived,
    unread_message_count,
)
from app.models.communication import ConversationParticipant


def _pagination(default_per_page=20):
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", str(default_per_page)))
    except (TypeError, ValueError):
        return None
    if page < 1 or per_page < 1:
        return None
    return page, per_page


def _api_error(error):
    return jsonify(error={"code": error.code, "message": str(error)}), error.status_code


def _conversation_json(conversation, user):
    other_id = (
        conversation.participant_high_id
        if conversation.participant_low_id == user.id
        else conversation.participant_low_id
    )
    from app.models.identity import User

    other = db.session.get(User, other_id)
    return {
        "id": conversation.id,
        "participant": {
            "id": other.id,
            "full_name": other.full_name,
        },
        "created_at": conversation.created_at.isoformat() if conversation.created_at else None,
    }


@messaging_bp.get("/messages")
@login_required
def index():
    pagination = _pagination()
    if pagination is None:
        abort(400)
    archived = request.args.get("archived") == "1"
    conversations = list_conversations(current_user, *pagination, archived=archived)
    from app.profiles.services import get_public_profile

    public_profiles = {
        item.conversation.id: profile
        for item in conversations.items
        if (profile := get_public_profile(item.other_user.id)) is not None
    }
    return render_template(
        "messaging/index.html",
        conversations=conversations,
        archived=archived,
        public_profiles=public_profiles,
    )


@messaging_bp.post("/messages/new/<int:user_id>")
@login_required
def start(user_id):
    try:
        conversation, _ = get_or_create_conversation(current_user, user_id)
    except MessageError as error:
        flash(str(error), "danger")
        return redirect(url_for("profiles.public_profile", user_id=user_id))
    return redirect(
        url_for("messaging.conversation", conversation_id=conversation.id)
    )


@messaging_bp.route("/messages/<int:conversation_id>", methods=["GET", "POST"])
@login_required
def conversation(conversation_id):
    try:
        current = get_conversation(current_user, conversation_id)
    except MessageError as error:
        abort(error.status_code)
    message_body = ""
    composer_error = None
    client_message_id = secrets.token_hex(16)
    if request.method == "POST":
        message_body = request.form.get("body", "")
        client_message_id = request.form.get("client_message_id") or client_message_id
        try:
            message, _ = send_message(
                current_user,
                conversation_id,
                message_body,
                client_message_id,
            )
        except MessageError as error:
            composer_error = str(error)
            client_message_id = secrets.token_hex(16)
        else:
            return redirect(
                url_for(
                    "messaging.conversation",
                    conversation_id=conversation_id,
                    _anchor=f"message-{message.id}",
                )
            )

    pagination = _pagination(30)
    if pagination is None:
        abort(400)
    mark_conversation_read(current_user, conversation_id)
    messages = list_messages(current_user, conversation_id, *pagination)
    state = db.session.scalar(
        select(ConversationParticipant).where(
            ConversationParticipant.user_id == current_user.id,
            ConversationParticipant.conversation_id == current.id,
        )
    )
    other_user = (
        current.participant_high
        if current.participant_low_id == current_user.id
        else current.participant_low
    )
    from app.profiles.services import get_public_profile

    public_profile = get_public_profile(other_user.id)
    display_name = other_user.full_name if public_profile else "Nkabom member"
    return render_template(
        "messaging/conversation.html",
        conversation=current,
        other_user=other_user,
        public_profile=public_profile,
        display_name=display_name,
        messages=messages,
        archived=state.archived_at is not None,
        message_body=message_body,
        composer_error=composer_error,
        client_message_id=client_message_id,
        message_max_length=MESSAGE_MAX_LENGTH,
    )


@messaging_bp.post("/messages/<int:conversation_id>/archive")
@login_required
def archive(conversation_id):
    try:
        set_conversation_archived(current_user, conversation_id, True)
    except MessageError as error:
        abort(error.status_code)
    flash("Conversation archived.", "success")
    return redirect(url_for("messaging.index"))


@messaging_bp.post("/messages/<int:conversation_id>/restore")
@login_required
def restore(conversation_id):
    try:
        set_conversation_archived(current_user, conversation_id, False)
    except MessageError as error:
        abort(error.status_code)
    flash("Conversation moved to your inbox.", "success")
    return redirect(url_for("messaging.conversation", conversation_id=conversation_id))


@messaging_bp.post("/messages/<int:conversation_id>/messages/<int:message_id>/hide")
@login_required
def html_hide_message(conversation_id, message_id):
    try:
        hide_message(current_user, conversation_id, message_id)
    except MessageError as error:
        abort(error.status_code)
    flash("Message hidden from your conversation.", "success")
    return redirect(url_for("messaging.conversation", conversation_id=conversation_id))


@messaging_bp.get("/api/v1/messages/conversations")
@login_required
def api_conversations():
    pagination = _pagination()
    if pagination is None:
        return jsonify(error={"code": "INVALID_PAGINATION", "message": "Invalid page values."}), 400
    archived = request.args.get("archived", "").casefold() in {"1", "true", "yes"}
    results = list_conversations(current_user, *pagination, archived=archived)
    return jsonify(
        conversations=[conversation_summary(item) for item in results.items],
        unread_total=unread_message_count(current_user),
        pagination={
            "page": results.page,
            "pages": results.pages,
            "total": results.total,
        },
    )


@messaging_bp.post("/api/v1/messages/conversations")
@login_required
def api_start_conversation():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400
    try:
        other_user_id = int(body.get("participant_id"))
        conversation, created = get_or_create_conversation(current_user, other_user_id)
    except (TypeError, ValueError) as error:
        if isinstance(error, MessageError):
            return _api_error(error)
        return jsonify(error={"code": "INVALID_PARTICIPANT", "message": "A valid participant_id is required."}), 400
    return jsonify(conversation=_conversation_json(conversation, current_user)), 201 if created else 200


@messaging_bp.get("/api/v1/messages/conversations/<int:conversation_id>/messages")
@login_required
def api_messages(conversation_id):
    pagination = _pagination(30)
    if pagination is None:
        return jsonify(error={"code": "INVALID_PAGINATION", "message": "Invalid page values."}), 400
    try:
        messages = list_messages(current_user, conversation_id, *pagination)
        read_cursor = mark_conversation_read(current_user, conversation_id)
    except MessageError as error:
        return _api_error(error)
    return jsonify(
        messages=message_summaries(messages.items, current_user.id),
        pagination={
            "page": messages.page,
            "pages": messages.pages,
            "total": messages.total,
        },
        last_read_message_id=read_cursor,
    )


@messaging_bp.post("/api/v1/messages/conversations/<int:conversation_id>/messages")
@login_required
def api_send_message(conversation_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400
    try:
        message, created = send_message(
            current_user,
            conversation_id,
            body.get("body"),
            body.get("client_message_id"),
        )
    except MessageError as error:
        return _api_error(error)
    return jsonify(message=message_summary(message, current_user.id)), 201 if created else 200


@messaging_bp.post("/api/v1/messages/conversations/<int:conversation_id>/read")
@login_required
def api_mark_read(conversation_id):
    try:
        cursor = mark_conversation_read(current_user, conversation_id)
    except MessageError as error:
        return _api_error(error)
    return jsonify(status="read", last_read_message_id=cursor), 200


@messaging_bp.post("/api/v1/messages/conversations/<int:conversation_id>/archive")
@login_required
def api_archive(conversation_id):
    try:
        set_conversation_archived(current_user, conversation_id, True)
    except MessageError as error:
        return _api_error(error)
    return jsonify(status="archived"), 200


@messaging_bp.post("/api/v1/messages/conversations/<int:conversation_id>/restore")
@login_required
def api_restore(conversation_id):
    try:
        set_conversation_archived(current_user, conversation_id, False)
    except MessageError as error:
        return _api_error(error)
    return jsonify(status="restored"), 200


@messaging_bp.post("/api/v1/messages/conversations/<int:conversation_id>/messages/<int:message_id>/hide")
@login_required
def api_hide_message(conversation_id, message_id):
    try:
        hide_message(current_user, conversation_id, message_id)
    except MessageError as error:
        return _api_error(error)
    return jsonify(status="hidden"), 200