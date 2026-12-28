from flask import Blueprint

mobile_auth_bp = Blueprint("mobile_auth", __name__, url_prefix="/api/v1/mobile/auth")

from app.mobile_auth import routes  # noqa: E402,F401
