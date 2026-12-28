from functools import wraps
from flask import g, jsonify, request
from flask_login import login_user

from app.auth.services import AuthError
from app.mobile_auth.services import verify_access_token


def _extract_bearer_token() -> str:
    auth_header = request.headers.get("Authorization", "")
    if not auth_header:
        return None
    parts = auth_header.split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def mobile_auth_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = _extract_bearer_token()
        if not token:
            return (
                jsonify(
                    error={
                        "code": "AUTHENTICATION_REQUIRED",
                        "message": "Authorization: Bearer <access_token> header is required.",
                    }
                ),
                401,
            )
        try:
            user, session = verify_access_token(token)
        except AuthError as error:
            return (
                jsonify(error={"code": error.code, "message": str(error)}),
                error.status_code,
            )
        g.current_user = user
        g.mobile_session = session
        return f(*args, **kwargs)

    return decorated
