from flask import Blueprint


messaging_bp = Blueprint("messaging", __name__)

from app.messaging import routes  # noqa: E402,F401