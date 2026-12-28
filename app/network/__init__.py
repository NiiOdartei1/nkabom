from flask import Blueprint


network_bp = Blueprint("network", __name__)

from app.network import routes  # noqa: E402,F401