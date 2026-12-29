from flask import abort, current_app, jsonify, render_template, request
from flask_login import current_user, login_required

from app.recommendations import recommendations_bp
from app.recommendations.engagement_services import (
    EngagementError,
    get_professional_engagement,
    parse_analytics_window,
    validate_analytics_pagination,
)
from app.services.activity_service import RateLimitExceeded, consume_rate_limit


def _rate_limit_analytics(user):
    consume_rate_limit(
        user,
        "engagement_analytics",
        current_app.config.get("RATE_LIMIT_ENGAGEMENT_ANALYTICS", 60),
        60,
    )


def _error_response(error):
    return jsonify(error={"code": error.code, "message": str(error)}), error.status_code


def _analytics_request():
    window = parse_analytics_window(
        request.args.get("start_date"),
        request.args.get("end_date"),
    )
    page, per_page = validate_analytics_pagination(
        request.args.get("page", "1"),
        request.args.get("per_page", "10"),
    )
    return window, page, per_page


def _serialize_analytics(analytics):
    best_posts = analytics["best_posts"]
    return {
        **{key: value for key, value in analytics.items() if key != "best_posts"},
        "best_posts": {
            "items": best_posts.items,
            "pagination": {
                "page": best_posts.page,
                "per_page": best_posts.per_page,
                "pages": best_posts.pages,
                "total": best_posts.total,
                "has_next": best_posts.has_next,
                "has_prev": best_posts.has_prev,
            },
        },
    }


@recommendations_bp.get("/analytics/my-content")
@login_required
def my_content_analytics():
    try:
        window, page, per_page = _analytics_request()
    except EngagementError as error:
        abort(error.status_code, description=str(error))
    try:
        _rate_limit_analytics(current_user)
    except RateLimitExceeded as error:
        abort(429, description=str(error))
    try:
        analytics = get_professional_engagement(
            current_user,
            window,
            page=page,
            per_page=per_page,
        )
    except EngagementError as error:
        abort(error.status_code, description=str(error))
    return render_template(
        "recommendations/my_content_analytics.html",
        analytics=analytics,
    )


@recommendations_bp.get("/api/v1/recommendations/engagement/me")
@login_required
def api_my_content_analytics():
    try:
        window, page, per_page = _analytics_request()
        _rate_limit_analytics(current_user)
        analytics = get_professional_engagement(
            current_user,
            window,
            page=page,
            per_page=per_page,
        )
    except EngagementError as error:
        return _error_response(error)
    except RateLimitExceeded as error:
        return jsonify(error={"code": "RATE_LIMITED", "message": str(error)}), 429
    return jsonify(analytics=_serialize_analytics(analytics))
