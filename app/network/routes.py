from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import and_, or_, select

from app.extensions import db
from app.models.identity import User
from app.models.networking import Connection, ConnectionRequest, Following
from app.network import network_bp
from app.network.services import (
    NetworkError,
    accept_connection_request,
    block_user,
    connection_dates,
    follow_user,
    is_blocked_between,
    list_connection_requests,
    list_connections,
    list_followers,
    list_following,
    network_relationship_summaries,
    reject_connection_request,
    remove_connection,
    send_connection_request,
    unblock_user,
    unfollow_user,
    user_summary,
    withdraw_connection_request,
)


def _api_error(error):
    return jsonify(error={"code": error.code, "message": str(error)}), error.status_code


def _page():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "20"))
    except (TypeError, ValueError):
        return None
    return (page, per_page) if page >= 1 and per_page >= 1 else None


def _request_data(item):
    requester = db.session.get(User, item.requester_id)
    recipient = db.session.get(User, item.recipient_id)
    return {
        "id": item.id,
        "status": item.status,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "requester": user_summary(requester),
        "recipient": user_summary(recipient),
    }


def _connection_card(user, connected_at):
    summary = user_summary(user)
    profile = user.professional_profile
    profile_is_public = profile is not None and profile.visibility == "public"
    profile_photo_url = None
    if profile_is_public and profile.profile_photo_key:
        profile_photo_url = url_for(
            "profiles.profile_media",
            user_id=user.id,
            slot="profile",
            filename=profile.profile_photo_key.rsplit("/", 1)[-1],
        )
    return {
        **summary,
        "profile_is_public": profile_is_public,
        "profile_photo_url": profile_photo_url,
        "connected_at": connected_at,
    }


def _incoming_request_card(item):
    requester = db.session.get(User, item.requester_id)
    return {
        "id": item.id,
        "requested_at": item.created_at,
        "person": _connection_card(requester, None),
    }


def _outgoing_request_card(item):
    recipient = db.session.get(User, item.recipient_id)
    return {
        "id": item.id,
        "status": item.status,
        "sent_at": item.created_at,
        "person": _connection_card(recipient, None),
    }


def _network_profile_owner(user_id):
    is_owner = current_user.is_authenticated and current_user.id == user_id
    if is_owner:
        from app.profiles.services import get_owner_profile

        owner = current_user
        profile = get_owner_profile(owner)
    else:
        if current_user.is_authenticated and is_blocked_between(current_user.id, user_id):
            abort(404)
        from app.profiles.services import get_public_profile

        profile = get_public_profile(user_id)
        if profile is None:
            abort(404)
        owner = db.session.get(User, user_id)
    return owner, profile, is_owner


def _network_profile_url(owner, is_owner):
    return (
        url_for("profiles.my_profile")
        if is_owner
        else url_for("profiles.public_profile", user_id=owner.id)
    )


def _network_person_cards(users, viewer_id):
    people_ids = [user.id for user in users]
    relationships = network_relationship_summaries(viewer_id, people_ids)
    cards = []
    for user in users:
        person = _connection_card(user, None)
        relationship = relationships[user.id]
        person.update(
            relationship,
            can_follow=(
                viewer_id is not None
                and viewer_id != user.id
                and person["profile_is_public"]
            ),
            can_connect=(
                viewer_id is not None
                and viewer_id != user.id
                and person["profile_is_public"]
                and not relationship["is_connected"]
                and not relationship["request_pending"]
            ),
        )
        cards.append(person)
    return cards


def _safe_redirect(default_endpoint, **values):
    target = request.form.get("next", "")
    if (
        isinstance(target, str)
        and target.startswith("/")
        and not target.startswith("//")
        and "\\" not in target
    ):
        return redirect(target)
    return redirect(url_for(default_endpoint, **values))


@network_bp.get("/network/connections")
@login_required
def connections():
    pagination = _page()
    if pagination is None:
        abort(400)
    results = list_connections(current_user, *pagination)
    dates = connection_dates(current_user, [user.id for user in results.items])
    return render_template(
        "network/my_connections.html",
        pagination=results,
        connections=[
            _connection_card(user, dates.get(user.id))
            for user in results.items
        ],
    )


@network_bp.get("/network/requests/incoming")
@login_required
def incoming_requests():
    pagination = _page()
    if pagination is None:
        abort(400)
    results = list_connection_requests(current_user, incoming=True, page=pagination[0], per_page=pagination[1])
    return render_template(
        "network/my_incoming_requests.html",
        pagination=results,
        requests=[_incoming_request_card(item) for item in results.items],
    )


@network_bp.get("/network/requests/outgoing")
@login_required
def outgoing_requests():
    pagination = _page()
    if pagination is None:
        abort(400)
    results = list_connection_requests(current_user, incoming=False, page=pagination[0], per_page=pagination[1])
    return render_template(
        "network/my_outgoing_requests.html",
        pagination=results,
        requests=[_outgoing_request_card(item) for item in results.items],
    )


@network_bp.get("/network/users/<int:user_id>/followers")
def followers(user_id):
    page = _page()
    if page is None:
        abort(400)

    owner, owner_profile, is_owner = _network_profile_owner(user_id)

    results = list_followers(
        user_id,
        *page,
        viewer_id=current_user.id if current_user.is_authenticated else None,
    )
    viewer_id = current_user.id if current_user.is_authenticated else None
    owner_is_public = owner_profile.visibility == "public"
    return render_template(
        "network/my_followers.html",
        owner=owner,
        owner_profile_url=_network_profile_url(owner, is_owner)
        if is_owner or owner_is_public
        else None,
        pagination=results,
        followers=_network_person_cards(results.items, viewer_id),
        page=page[0],
    )


@network_bp.get("/network/users/<int:user_id>/following")
def following(user_id):
    page = _page()
    if page is None:
        abort(400)
    owner, owner_profile, is_owner = _network_profile_owner(user_id)
    results = list_following(
        user_id,
        *page,
        viewer_id=current_user.id if current_user.is_authenticated else None,
    )
    viewer_id = current_user.id if current_user.is_authenticated else None
    return render_template(
        "network/my_following.html",
        owner=owner,
        owner_profile_url=_network_profile_url(owner, is_owner)
        if is_owner or owner_profile.visibility == "public"
        else None,
        pagination=results,
        people=_network_person_cards(results.items, viewer_id),
        page=page[0],
    )


@network_bp.post("/network/requests/<int:user_id>/send")
@login_required
def html_send_request(user_id):
    try:
        send_connection_request(current_user, user_id)
    except NetworkError as error:
        flash(str(error), "danger")
    else:
        flash("Connection request sent.", "success")
    return _safe_redirect("search.people")


@network_bp.post("/network/requests/<int:request_id>/<action>")
@login_required
def html_request_action(request_id, action):
    actions = {
        "accept": accept_connection_request,
        "reject": reject_connection_request,
        "withdraw": withdraw_connection_request,
    }
    if action not in actions:
        abort(404)
    try:
        actions[action](current_user, request_id)
    except NetworkError as error:
        flash(str(error), "danger")
    else:
        labels = {"accept": "accepted", "reject": "rejected", "withdraw": "withdrawn"}
        flash(f"Connection request {labels[action]}.", "success")
    return _safe_redirect("network.connections")


@network_bp.post("/network/connections/<int:user_id>/remove")
@login_required
def html_remove_connection(user_id):
    try:
        remove_connection(current_user, user_id)
    except NetworkError as error:
        flash(str(error), "danger")
    else:
        flash("Connection removed.", "success")
    return _safe_redirect("network.connections")


@network_bp.post("/network/follow/<int:user_id>")
@login_required
def html_follow(user_id):
    try:
        follow_user(current_user, user_id)
    except NetworkError as error:
        flash(str(error), "danger")
    else:
        flash("You are now following this professional.", "success")
    return _safe_redirect("profiles.public_profile", user_id=user_id)


@network_bp.post("/network/unfollow/<int:user_id>")
@login_required
def html_unfollow(user_id):
    try:
        unfollow_user(current_user, user_id)
    except NetworkError as error:
        flash(str(error), "danger")
    else:
        flash("You unfollowed this professional.", "success")
    return _safe_redirect("network.following", user_id=current_user.id)


@network_bp.post("/network/block/<int:user_id>")
@login_required
def html_block(user_id):
    try:
        block_user(current_user, user_id)
    except NetworkError as error:
        flash(str(error), "danger")
    else:
        flash("Professional blocked.", "success")
    return _safe_redirect("profiles.my_profile")


@network_bp.post("/network/unblock/<int:user_id>")
@login_required
def html_unblock(user_id):
    try:
        unblock_user(current_user, user_id)
    except NetworkError as error:
        flash(str(error), "danger")
    else:
        flash("Professional unblocked.", "success")
    return _safe_redirect("profiles.my_profile")


def _api_page():
    page = _page()
    if page is None:
        return None, (jsonify(error={"code": "INVALID_PAGINATION", "message": "Invalid page values."}), 400)
    return page, None


@network_bp.post("/api/v1/network/requests/<int:user_id>")
@login_required
def api_send_request(user_id):
    try:
        request_record = send_connection_request(current_user, user_id)
    except NetworkError as error:
        return _api_error(error)
    return jsonify(request=_request_data(request_record)), 201


@network_bp.post("/api/v1/network/requests/<int:request_id>/accept")
@login_required
def api_accept_request(request_id):
    try:
        item = accept_connection_request(current_user, request_id)
    except NetworkError as error:
        return _api_error(error)
    return jsonify(request=_request_data(item)), 200


@network_bp.post("/api/v1/network/requests/<int:request_id>/reject")
@login_required
def api_reject_request(request_id):
    try:
        item = reject_connection_request(current_user, request_id)
    except NetworkError as error:
        return _api_error(error)
    return jsonify(request=_request_data(item)), 200


@network_bp.post("/api/v1/network/requests/<int:request_id>/withdraw")
@login_required
def api_withdraw_request(request_id):
    try:
        item = withdraw_connection_request(current_user, request_id)
    except NetworkError as error:
        return _api_error(error)
    return jsonify(request=_request_data(item)), 200


@network_bp.delete("/api/v1/network/connections/<int:user_id>")
@login_required
def api_remove_connection(user_id):
    try:
        remove_connection(current_user, user_id)
    except NetworkError as error:
        return _api_error(error)
    return jsonify(status="removed"), 200


@network_bp.get("/api/v1/network/connections")
@login_required
def api_connections():
    page, error = _api_page()
    if error:
        return error
    results = list_connections(current_user, *page)
    return jsonify(
        people=[user_summary(user) for user in results.items],
        pagination={"page": results.page, "pages": results.pages, "total": results.total},
    )


@network_bp.get("/api/v1/network/requests/incoming")
@login_required
def api_incoming_requests():
    page, error = _api_page()
    if error:
        return error
    results = list_connection_requests(current_user, True, *page)
    return jsonify(
        requests=[_request_data(item) for item in results.items],
        pagination={"page": results.page, "pages": results.pages, "total": results.total},
    )


@network_bp.get("/api/v1/network/requests/outgoing")
@login_required
def api_outgoing_requests():
    page, error = _api_page()
    if error:
        return error
    results = list_connection_requests(current_user, False, *page)
    return jsonify(
        requests=[_request_data(item) for item in results.items],
        pagination={"page": results.page, "pages": results.pages, "total": results.total},
    )


@network_bp.post("/api/v1/network/following/<int:user_id>")
@login_required
def api_follow(user_id):
    try:
        follow_user(current_user, user_id)
    except NetworkError as error:
        return _api_error(error)
    return jsonify(status="following"), 201


@network_bp.delete("/api/v1/network/following/<int:user_id>")
@login_required
def api_unfollow(user_id):
    try:
        unfollow_user(current_user, user_id)
    except NetworkError as error:
        return _api_error(error)
    return jsonify(status="unfollowed"), 200


def _api_people_list(results):
    return jsonify(
        people=[user_summary(user) for user in results.items],
        pagination={"page": results.page, "pages": results.pages, "total": results.total},
    )


@network_bp.get("/api/v1/network/users/<int:user_id>/followers")
def api_followers(user_id):
    page, error = _api_page()
    if error:
        return error
    results = list_followers(
        user_id,
        *page,
        viewer_id=current_user.id if current_user.is_authenticated else None,
    )
    return _api_people_list(results)


@network_bp.get("/api/v1/network/users/<int:user_id>/following")
def api_following(user_id):
    page, error = _api_page()
    if error:
        return error
    results = list_following(
        user_id,
        *page,
        viewer_id=current_user.id if current_user.is_authenticated else None,
    )
    return _api_people_list(results)


@network_bp.post("/api/v1/network/blocks/<int:user_id>")
@login_required
def api_block(user_id):
    try:
        block_user(current_user, user_id)
    except NetworkError as error:
        return _api_error(error)
    return jsonify(status="blocked"), 201


@network_bp.delete("/api/v1/network/blocks/<int:user_id>")
@login_required
def api_unblock(user_id):
    try:
        unblock_user(current_user, user_id)
    except NetworkError as error:
        return _api_error(error)
    return jsonify(status="unblocked"), 200
