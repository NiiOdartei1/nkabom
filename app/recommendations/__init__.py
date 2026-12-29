from flask import Blueprint


recommendations_bp = Blueprint("recommendations", __name__)

from app.recommendations import routes  # noqa: E402,F401
from app.recommendations import career_routes  # noqa: E402,F401
from app.recommendations import network_routes  # noqa: E402,F401
from app.recommendations import engagement_routes  # noqa: E402,F401
