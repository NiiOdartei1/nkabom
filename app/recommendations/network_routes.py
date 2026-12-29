from flask import current_app, jsonify, request
from flask_login import current_user, login_required

from app.recommendations import recommendations_bp
from app.recommendations.core import IntelligenceError, api_error_payload
from app.recommendations.network_services import (
    recommend_network,
)
from app.services.activity_service import RateLimitExceeded, consume_rate_limit


def _pagination_args():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "20"))
    except (TypeError, ValueError):
        return None
    if page < 1 or per_page < 1 or per_page > 50:
        return None
    return page, per_page


@recommendations_bp.get("/api/v1/recommendations/network")
@login_required
def api_network_recommendations():
    pagination = _pagination_args()
    if pagination is None:
        return jsonify(
            error={
                "code": "INVALID_PAGINATION",
                "message": "Page must be positive and page size must be from 1 to 50.",
            }
        ), 400
    try:
        consume_rate_limit(
            current_user,
            "network_recommendations",
            current_app.config.get("RATE_LIMIT_SEARCH", 60),
            60,
        )
    except RateLimitExceeded as error:
        return jsonify(error={"code": "RATE_LIMITED", "message": str(error)}), 429
    try:
        results = recommend_network(
            current_user.id,
            page=pagination[0],
            per_page=pagination[1],
        )
    except IntelligenceError as error:
        return jsonify(api_error_payload(error)), error.status_code
    return jsonify(
        recommendations=results.items,
        pagination={
            "page": results.page,
            "per_page": results.per_page,
            "pages": results.pages,
            "total": results.total,
            "has_next": results.has_next,
            "has_prev": results.has_prev,
        },
    )


@recommendations_bp.get("/api/v1/recommendations/network/categories")
@login_required
def api_network_categories():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "20"))
    except (TypeError, ValueError):
        return jsonify(
            error={
                "code": "INVALID_PAGINATION",
                "message": "Page must be positive and page size must be from 1 to 50.",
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
        results = recommend_network(current_user.id, page=1, per_page=50)
    except IntelligenceError as error:
        return jsonify(api_error_payload(error)), error.status_code
    all_category_names = list(results.categories)
    start = (page - 1) * per_page
    category_names = all_category_names[start:start + per_page]
    return jsonify(
        categories={
            name: results.categories[name]
            for name in category_names
        },
        pagination={
            "page": page,
            "per_page": per_page,
            "pages": math_pages(len(all_category_names), per_page),
            "total": len(all_category_names),
            "has_next": page * per_page < len(all_category_names),
            "has_prev": page > 1,
        },
    )


def math_pages(total, per_page):
    import math
    return math.ceil(total / per_page) if total else 0
