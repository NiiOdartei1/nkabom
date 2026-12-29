from flask import abort, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required

from app.applications import applications_bp
from app.applications.services import (
    APPLICATION_TRANSITIONS,
    APPLICANT_WITHDRAWABLE_STATUSES,
    ApplicationError,
    add_internal_note,
    application_document,
    application_summary,
    apply_for_job,
    get_application_access,
    list_job_applications,
    list_my_applications,
    update_application_status,
    withdraw_application,
)
APPLICATION_STATUS_PRESENTATION = {
    "submitted": {
        "label": "Submitted",
        "description": "Your application was received.",
        "class": "submitted",
    },
    "under_review": {
        "label": "Under Review",
        "description": "The employer is reviewing your application.",
        "class": "review",
    },
    "shortlisted": {
        "label": "Shortlisted",
        "description": "You have progressed to the next stage.",
        "class": "shortlisted",
    },
    "interview": {
        "label": "Interview",
        "description": "Your application is at the interview stage.",
        "class": "interview",
    },
    "offered": {
        "label": "Offered",
        "description": "The application is marked as offered.",
        "class": "offered",
    },
    "hired": {
        "label": "Hired",
        "description": "The application is marked as hired.",
        "class": "hired",
    },
    "rejected": {
        "label": "Rejected",
        "description": "The employer has closed your application without selecting you.",
        "class": "rejected",
    },
    "withdrawn": {
        "label": "Withdrawn",
        "description": "You withdrew this application.",
        "class": "withdrawn",
    },
}


def _api_error(error):
    return jsonify(error={"code": error.code, "message": str(error)}), error.status_code


def _pagination():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "20"))
    except (TypeError, ValueError):
        return None
    return (page, per_page) if page >= 1 and per_page >= 1 else None


def _document_uploads():
    files = request.files.getlist("documents")
    types = request.form.getlist("document_types")
    if len(files) != len(types):
        raise ApplicationError(
            "INVALID_DOCUMENT",
            "Each uploaded document needs a document_types value.",
        )
    return list(zip(types, files))


@applications_bp.get("/applications")
@login_required
def index():
    from app.jobs.services import public_job_ids

    pagination = _pagination()
    if pagination is None:
        abort(400)
    applications = list_my_applications(current_user, *pagination)
    return render_template(
        "jobs/applications/index.html",
        applications=applications,
        visible_job_ids=public_job_ids([item.job_id for item in applications.items]),
        status_presentation=APPLICATION_STATUS_PRESENTATION,
    )


@applications_bp.get("/applications/<int:application_id>")
@login_required
def detail(application_id):
    try:
        application, recruiter = get_application_access(current_user, application_id)
    except ApplicationError as error:
        abort(error.status_code)
    from app.jobs.services import public_job_ids

    job_public = application.job_id in public_job_ids([application.job_id])
    status_history = sorted(
        application.status_history,
        key=lambda entry: (entry.created_at, entry.id),
    )
    return render_template(
        "jobs/applications/detail.html",
        application=application,
        summary=application_summary(application, include_internal=recruiter),
        recruiter=recruiter,
        job_public=job_public,
        status_history=status_history,
        status_presentation=APPLICATION_STATUS_PRESENTATION,
        can_withdraw=(
            not recruiter
            and application.status in APPLICANT_WITHDRAWABLE_STATUSES
        ),
    )


@applications_bp.post("/applications/<int:application_id>/withdraw")
@login_required
def html_withdraw(application_id):
    try:
        withdraw_application(current_user, application_id)
        flash("Your application was withdrawn.", "success")
    except ApplicationError as error:
        flash(str(error), "danger")
    return redirect(url_for("applications.detail", application_id=application_id))


@applications_bp.get("/organizations/<int:organization_id>/jobs/<int:job_id>/applications")
@login_required
def employer_applications(organization_id, job_id):
    pagination = _pagination()
    if pagination is None:
        abort(400)
    try:
        results = list_job_applications(current_user, job_id, *pagination)
    except ValueError as error:
        if hasattr(error, "status_code"):
            if error.status_code == 403:
                return (
                    render_template(
                        "jobs/applications/employer_forbidden.html",
                        organization_id=organization_id,
                    ),
                    403,
                )
            abort(error.status_code)
        raise
    if results.items and results.items[0].job.organization_id != organization_id:
        abort(404)
    from app.extensions import db
    from app.models.recruitment import Job

    job = db.session.get(Job, job_id)
    if job is None or job.organization_id != organization_id:
        abort(404)
    from app.jobs.services import public_job_ids
    from app.network.services import is_blocked_between
    from app.profiles.services import get_public_profile

    public_profiles = {}
    latest_status_at = {}
    transition_options = {}
    for application in results.items:
        history = sorted(
            application.status_history,
            key=lambda entry: (entry.created_at, entry.id),
        )
        if history:
            latest_status_at[application.id] = history[-1].created_at
        transition_options[application.id] = [
            status
            for status in APPLICATION_TRANSITIONS
            if status in APPLICATION_TRANSITIONS[application.status]
        ]
        if not is_blocked_between(current_user.id, application.applicant_id):
            profile = get_public_profile(application.applicant_id)
            if profile is not None:
                public_profiles[application.id] = profile

    from app.recommendations.career_services import recommend_candidates_for_job
    from app.recommendations.core import EngineDisabledError

    try:
        candidate_recommendations = recommend_candidates_for_job(
            current_user,
            job_id,
            page=1,
            per_page=6,
        ).items
    except EngineDisabledError:
        candidate_recommendations = []

    return render_template(
        "jobs/applications/employer_list.html",
        job=job,
        applications=results,
        job_public=job.id in public_job_ids([job.id]),
        public_profiles=public_profiles,
        latest_status_at=latest_status_at,
        transition_options=transition_options,
        status_presentation=APPLICATION_STATUS_PRESENTATION,
        candidate_recommendations=candidate_recommendations,
    )


@applications_bp.post(
    "/organizations/<int:organization_id>/jobs/<int:job_id>/applications/<int:application_id>/status"
)
@login_required
def html_update_employer_status(organization_id, job_id, application_id):
    try:
        application, recruiter = get_application_access(current_user, application_id)
        if (
            not recruiter
            or application.job_id != job_id
            or application.job.organization_id != organization_id
        ):
            abort(404)
        update_application_status(
            current_user,
            application_id,
            request.form.get("status"),
        )
        flash("Application status updated.", "success")
    except ApplicationError as error:
        if error.status_code in {403, 404}:
            abort(error.status_code)
        flash(str(error), "danger")

    try:
        page = max(1, int(request.form.get("page", "1")))
    except (TypeError, ValueError):
        page = 1
    try:
        per_page = min(50, max(1, int(request.form.get("per_page", "20"))))
    except (TypeError, ValueError):
        per_page = 20
    return redirect(
        url_for(
            "applications.employer_applications",
            organization_id=organization_id,
            job_id=job_id,
            page=page,
            per_page=per_page,
        )
    )


@applications_bp.post("/applications/<int:application_id>/status")
@login_required
def html_update_status(application_id):
    try:
        update_application_status(
            current_user,
            application_id,
            request.form.get("status"),
            request.form.get("internal_note"),
        )
        flash("Application status updated.", "success")
    except ApplicationError as error:
        flash(str(error), "danger")
    return redirect(url_for("applications.detail", application_id=application_id))


@applications_bp.post("/applications/<int:application_id>/notes")
@login_required
def html_add_note(application_id):
    try:
        add_internal_note(current_user, application_id, request.form.get("content"))
        flash("Internal note added.", "success")
    except ApplicationError as error:
        flash(str(error), "danger")
    return redirect(url_for("applications.detail", application_id=application_id))


@applications_bp.get("/api/v1/applications")
@login_required
def api_index():
    pagination = _pagination()
    if pagination is None:
        return jsonify(error={"code": "INVALID_PAGINATION", "message": "Invalid page values."}), 400
    applications = list_my_applications(current_user, *pagination)
    return jsonify(
        applications=[application_summary(item) for item in applications.items],
        pagination={
            "page": applications.page,
            "pages": applications.pages,
            "total": applications.total,
        },
    )


@applications_bp.post("/api/v1/applications")
@login_required
def api_apply():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else request.form.to_dict()
    try:
        job_id = int(body.get("job_id"))
        uploads = _document_uploads() if request.files else []
        application = apply_for_job(
            current_user,
            job_id,
            body.get("cover_letter"),
            uploads,
        )
    except (ApplicationError, ValueError) as error:
        if hasattr(error, "code") and hasattr(error, "status_code"):
            return _api_error(error)
        return jsonify(error={"code": "INVALID_JOB_ID", "message": "A valid job_id is required."}), 400
    return jsonify(application=application_summary(application)), 201


@applications_bp.get("/api/v1/applications/jobs/<int:job_id>")
@login_required
def api_job_applications(job_id):
    pagination = _pagination()
    if pagination is None:
        return jsonify(error={"code": "INVALID_PAGINATION", "message": "Invalid page values."}), 400
    try:
        results = list_job_applications(current_user, job_id, *pagination)
    except ValueError as error:
        if hasattr(error, "code"):
            return _api_error(error)
        return jsonify(error={"code": "INVALID_REQUEST", "message": str(error)}), 400
    return jsonify(
        applications=[application_summary(item, include_internal=True) for item in results.items],
        pagination={"page": results.page, "pages": results.pages, "total": results.total},
    )


@applications_bp.get("/api/v1/applications/<int:application_id>")
@login_required
def api_detail(application_id):
    try:
        application, recruiter = get_application_access(current_user, application_id)
    except ApplicationError as error:
        return _api_error(error)
    return jsonify(
        application=application_summary(application, include_internal=recruiter)
    )


@applications_bp.post("/api/v1/applications/<int:application_id>/withdraw")
@login_required
def api_withdraw(application_id):
    try:
        application = withdraw_application(current_user, application_id)
    except ApplicationError as error:
        return _api_error(error)
    return jsonify(application=application_summary(application))


@applications_bp.patch("/api/v1/applications/<int:application_id>/status")
@login_required
def api_update_status(application_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400
    try:
        application = update_application_status(
            current_user,
            application_id,
            body.get("status"),
            body.get("internal_note"),
        )
    except ApplicationError as error:
        return _api_error(error)
    return jsonify(application=application_summary(application, include_internal=True))


@applications_bp.post("/api/v1/applications/<int:application_id>/notes")
@login_required
def api_add_note(application_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400
    try:
        note = add_internal_note(current_user, application_id, body.get("content"))
    except ApplicationError as error:
        return _api_error(error)
    return jsonify(
        note={
            "id": note.id,
            "content": note.content,
            "created_at": note.created_at.isoformat() if note.created_at else None,
        }
    ), 201


@applications_bp.get("/api/v1/applications/<int:application_id>/documents/<int:document_id>")
@login_required
def api_document(application_id, document_id):
    try:
        document, file_object = application_document(
            current_user,
            application_id,
            document_id,
        )
    except ApplicationError as error:
        return _api_error(error)
    response = send_file(
        file_object,
        mimetype=document.content_type,
        as_attachment=True,
        download_name=document.original_name,
        conditional=False,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@applications_bp.get("/applications/<int:application_id>/documents/<int:document_id>")
@login_required
def html_document(application_id, document_id):
    try:
        document, file_object = application_document(
            current_user,
            application_id,
            document_id,
        )
    except ApplicationError as error:
        abort(error.status_code)
    response = send_file(
        file_object,
        mimetype=document.content_type,
        as_attachment=True,
        download_name=document.original_name,
        conditional=False,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
