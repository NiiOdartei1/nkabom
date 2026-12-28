from flask import jsonify, request

from app.auth.services import (
    AuthError,
    authenticate_user,
    issue_email_verification,
    register_user,
)
from app.mobile_auth import mobile_auth_bp
from app.mobile_auth.decorators import mobile_auth_required
from app.mobile_auth.services import (
    access_token_ttl,
    get_active_mobile_sessions,
    issue_mobile_session,
    refresh_mobile_session,
    refresh_token_ttl,
    revoke_all_mobile_sessions,
    revoke_mobile_session,
)


def _api_error(error: AuthError):
    return jsonify(error={"code": error.code, "message": str(error)}), error.status_code


def _json_body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _user_json(user):
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "email_verified": user.email_verified_at is not None,
    }


def _session_json(session, current_session_id=None):
    return {
        "id": session.id,
        "device_name": session.device_name,
        "device_platform": session.device_platform,
        "device_id": session.device_id,
        "created_at": session.created_at.isoformat() if session.created_at else None,
        "last_used_at": session.last_used_at.isoformat() if session.last_used_at else None,
        "is_current": session.id == current_session_id if current_session_id else False,
    }


def _token_response(session, access_token, refresh_token):
    return {
        "user": _user_json(session.user),
        "tokens": {
            "token_type": "Bearer",
            "access_token": access_token,
            "refresh_token": refresh_token,
            "access_expires_in": access_token_ttl(),
            "refresh_expires_in": refresh_token_ttl(),
        },
        "session": _session_json(session, current_session_id=session.id),
    }


@mobile_auth_bp.post("/register")
def register():
    body = _json_body()
    if body is None:
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400

    full_name = body.get("full_name")
    email = body.get("email")
    password = body.get("password")
    device_name = body.get("device_name")
    device_platform = body.get("device_platform")
    device_id = body.get("device_id")

    try:
        user, token = register_user(full_name, email, password)
    except AuthError as error:
        return _api_error(error)

    if token is not None:
        # Email verification required before session creation
        from app.auth.routes import _send_verification

        _send_verification(user, token)
        return (
            jsonify(
                user=_user_json(user),
                status="verification_required",
                message="Registration successful. Check your email for verification instructions.",
            ),
            201,
        )

    # Issue mobile session & tokens immediately if verification not required
    session, access_token, refresh_token = issue_mobile_session(
        user=user,
        device_name=device_name,
        device_platform=device_platform,
        device_id=device_id,
    )
    response_data = _token_response(session, access_token, refresh_token)
    response_data["status"] = "registered"
    return jsonify(response_data), 201


@mobile_auth_bp.post("/login")
def login():
    body = _json_body()
    if body is None:
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400

    email = body.get("email")
    password = body.get("password")
    device_name = body.get("device_name")
    device_platform = body.get("device_platform")
    device_id = body.get("device_id")

    try:
        user = authenticate_user(email, password)
    except AuthError as error:
        return _api_error(error)

    try:
        session, access_token, refresh_token = issue_mobile_session(
            user=user,
            device_name=device_name,
            device_platform=device_platform,
            device_id=device_id,
        )
    except AuthError as error:
        return _api_error(error)

    return jsonify(_token_response(session, access_token, refresh_token)), 200


@mobile_auth_bp.post("/refresh")
def refresh():
    body = _json_body()
    refresh_token = body.get("refresh_token") if body else None

    if not refresh_token:
        # Fallback to Authorization: Bearer <refresh_token> if passed in header
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            refresh_token = auth_header.split()[1].strip()

    if not refresh_token:
        return (
            jsonify(
                error={
                    "code": "INVALID_REQUEST",
                    "message": "refresh_token JSON field or Bearer token is required.",
                }
            ),
            400,
        )

    try:
        session, access_token, new_refresh_token = refresh_mobile_session(refresh_token)
    except AuthError as error:
        return _api_error(error)

    return jsonify(_token_response(session, access_token, new_refresh_token)), 200


@mobile_auth_bp.post("/logout")
@mobile_auth_required
def logout():
    from flask import g

    try:
        revoke_mobile_session(g.mobile_session.id, g.current_user)
    except AuthError as error:
        return _api_error(error)

    return jsonify(status="logged_out", message="Successfully logged out of current device session."), 200


@mobile_auth_bp.post("/logout-all")
@mobile_auth_required
def logout_all():
    from flask import g

    try:
        revoke_all_mobile_sessions(g.current_user)
    except AuthError as error:
        return _api_error(error)

    return (
        jsonify(
            status="all_sessions_logged_out",
            message="Successfully logged out of all active mobile sessions.",
        ),
        200,
    )


@mobile_auth_bp.get("/me")
@mobile_auth_required
def me():
    from flask import g

    return jsonify(user=_user_json(g.current_user)), 200


@mobile_auth_bp.get("/sessions")
@mobile_auth_required
def sessions():
    from flask import g

    active_sessions = get_active_mobile_sessions(g.current_user)
    session_list = [
        _session_json(s, current_session_id=g.mobile_session.id)
        for s in active_sessions
    ]
    return jsonify(sessions=session_list), 200


@mobile_auth_bp.delete("/sessions/<session_id>")
@mobile_auth_required
def delete_session(session_id):
    from flask import g

    try:
        revoke_mobile_session(session_id, g.current_user)
    except AuthError as error:
        return _api_error(error)

    return (
        jsonify(
            status="session_revoked",
            message=f"Session {session_id} has been revoked.",
        ),
        200,
    )
