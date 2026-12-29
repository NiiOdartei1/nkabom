from flask import current_app, jsonify, request
from flask_login import current_user, login_required

from app.recommendations.core import IntelligenceError, api_error_payload
from app.recommendations import recommendations_bp
from app.recommendations.services import recommend_professionals
from app.services.activity_service import RateLimitExceeded, consume_rate_limit


@recommendations_bp.get("/api/v1/recommendations/professionals")
@login_required
def api_professionals():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "20"))
    except (TypeError, ValueError):
        return jsonify(
            error={
                "code": "INVALID_PAGINATION",
                "message": "Page and page size must be positive integers.",
            }
        ), 400
    if page < 1 or per_page < 1 or per_page > 50:
        return jsonify(
            error={
                "code": "INVALID_PAGINATION",
                "message": "Page must be positive and page size must be from 1 to 50.",
            }
        ), 400

    try:
        consume_rate_limit(
            current_user,
            "professional_recommendations",
            current_app.config.get("RATE_LIMIT_SEARCH", 60),
            60,
        )
    except RateLimitExceeded as error:
        return jsonify(
            error={"code": "RATE_LIMITED", "message": str(error)}
        ), 429

    try:
        recommendations = recommend_professionals(
            current_user.id,
            page=page,
            per_page=per_page,
        )
    except IntelligenceError as error:
        return jsonify(api_error_payload(error)), error.status_code

    return jsonify(
        recommendations=recommendations.items,
        pagination={
            "page": recommendations.page,
            "per_page": recommendations.per_page,
            "pages": recommendations.pages,
            "total": recommendations.total,
            "has_next": recommendations.has_next,
            "has_prev": recommendations.has_prev,
            "candidate_pool_limited": recommendations.candidate_pool_limited,
        },
    )
