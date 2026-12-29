from flask import current_app, jsonify, request
from flask_login import current_user, login_required

from app.companies.services import OrganizationError
from app.jobs.services import JobError
from app.recommendations import recommendations_bp
from app.recommendations.core import IntelligenceError, api_error_payload
from app.recommendations.career_services import (
    recommend_candidates_for_job,
    recommend_jobs_for_user,
)
from app.services.activity_service import RateLimitExceeded, consume_rate_limit


def _pagination_args():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "20"))
    except (TypeError, ValueError):
        return None
    return page, per_page


@recommendations_bp.get("/api/v1/recommendations/jobs")
@login_required
def api_recommended_jobs():
    pagination = _pagination_args()
    if pagination is None:
        return jsonify(
            error={
                "code": "INVALID_PAGINATION",
                "message": "Page and page size must be positive integers.",
            }
        ), 400
    try:
        consume_rate_limit(
            current_user,
            "career_job_recommendations",
            current_app.config.get("RATE_LIMIT_SEARCH", 60),
            60,
        )
    except RateLimitExceeded as error:
        return jsonify(error={"code": "RATE_LIMITED", "message": str(error)}), 429
    try:
        results = recommend_jobs_for_user(
            current_user,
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


@recommendations_bp.get("/api/v1/recommendations/jobs/<int:job_id>/candidates")
@login_required
def api_recommended_candidates(job_id):
    pagination = _pagination_args()
    if pagination is None:
        return jsonify(
            error={
                "code": "INVALID_PAGINATION",
                "message": "Page and page size must be positive integers.",
            }
        ), 400
    try:
        results = recommend_candidates_for_job(
            current_user,
            job_id,
            page=pagination[0],
            per_page=pagination[1],
        )
    except IntelligenceError as error:
        return jsonify(api_error_payload(error)), error.status_code
    except (JobError, OrganizationError) as error:
        status_code = getattr(error, "status_code", 403)
        return jsonify(error={"code": getattr(error, "code", "CAREER_ACCESS_DENIED"), "message": str(error)}), status_code
    return jsonify(
        candidates=results.items,
        pagination={
            "page": results.page,
            "per_page": results.per_page,
            "pages": results.pages,
            "total": results.total,
            "has_next": results.has_next,
            "has_prev": results.has_prev,
        },
    )
