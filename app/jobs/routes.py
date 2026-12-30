from datetime import date
from urllib.parse import urlsplit

from flask import abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select

from app.applications.services import ApplicationError, apply_for_job
from app.jobs import jobs_bp
from app.jobs.services import (
    EMPLOYMENT_TYPES,
    JOB_TRANSITIONS,
    WORK_ARRANGEMENTS,
    JobError,
    change_job_status,
    create_job,
    get_managed_job,
    get_public_job,
    job_summary,
    list_organization_jobs,
    list_member_organization_jobs,
    list_public_organization_jobs,
    public_job_ids,
    list_saved_jobs,
    organization_dashboard_metrics,
    save_job,
    search_jobs,
    unsave_job,
    update_job,
)
from app.extensions import db
from app.models.organizations import Organization
from app.models.professional import District, GhanaRegion, Industry
from app.models.recruitment import Job, JobApplication, SavedJob
from app.companies.services import (
    OrganizationError,
    RECRUITMENT_ROLES,
    get_membership,
    get_organization,
    require_membership,
)
from app.profiles.services import get_owner_profile, profile_completion


def _api_error(error):
    return jsonify(error={"code": error.code, "message": str(error)}), error.status_code


def _payload():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else request.form.to_dict()


def _job_form_catalogs():
    regions = db.session.scalars(select(GhanaRegion).order_by(GhanaRegion.name)).all()
    districts = db.session.scalars(
        select(District)
        .join(GhanaRegion)
        .order_by(GhanaRegion.name, District.name)
    ).all()
    districts_by_region = {}
    for district in districts:
        districts_by_region.setdefault(district.region.code, []).append(district)
    return {
        "regions": regions,
        "districts_by_region": districts_by_region,
        "industries": db.session.scalars(select(Industry).order_by(Industry.name)).all(),
        "employment_types": sorted(EMPLOYMENT_TYPES),
        "work_arrangements": sorted(WORK_ARRANGEMENTS),
    }


def _job_form_field_errors(error):
    field_by_code = {
        "INVALID_EMPLOYMENT_TYPE": "employment_type",
        "INVALID_WORK_ARRANGEMENT": "work_arrangement",
        "INVALID_INDUSTRY": "industry_id",
        "INVALID_REGION": "region_code",
        "INVALID_DISTRICT": "district_id",
        "INVALID_DATE": "application_deadline",
        "INVALID_SALARY_RANGE": "salary_max",
        "INVALID_EXPERIENCE_RANGE": "max_experience_years",
        "INVALID_SALARY_VISIBILITY": "salary_visible",
    }
    field = field_by_code.get(error.code)
    message = str(error)
    if error.code == "REQUIRED_FIELD":
        field = "title" if "Job title" in message else "description"
    elif error.code == "INVALID_SALARY":
        field = "salary_min" if "Minimum salary" in message else "salary_max"
    elif error.code == "INVALID_NUMBER":
        field = (
            "min_experience_years"
            if "Minimum experience" in message
            else "max_experience_years"
        )
    elif error.code == "FIELD_TOO_LONG":
        field_by_label = {
            "Job title": "title",
            "Job description": "description",
            "Responsibilities": "responsibilities",
            "Qualifications": "qualifications",
            "Experience requirements": "experience_description",
            "Location": "location",
            "Application instructions": "application_instructions",
        }
        field = next(
            (key for label, key in field_by_label.items() if message.startswith(label)),
            None,
        )
    elif error.code in {"TOO_MANY_VALUES", "INVALID_FIELD"}:
        if "Required documents" in message:
            field = "required_documents"
        elif "Skills" in message:
            field = "skills"
    return {field: message} if field else {}


def _render_job_form(organization, job, form_values=None, field_errors=None):
    return render_template(
        "jobs/create.html",
        organization=organization,
        job=job,
        form_values=form_values or {},
        field_errors=field_errors or {},
        **_job_form_catalogs(),
    )


def _pagination():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "20"))
    except (TypeError, ValueError):
        return None
    return (page, per_page) if page >= 1 and per_page >= 1 else None


def _job_directory_context(filters, jobs, per_page):
    filter_labels = (
        ("q", "Keywords"),
        ("employer", "Employer"),
        ("employment_type", "Employment type"),
        ("work_arrangement", "Work arrangement"),
        ("industry", "Industry"),
        ("region", "Region"),
        ("district", "District"),
        ("min_salary", "Minimum salary"),
        ("max_salary", "Maximum salary"),
        ("skill", "Skill"),
        ("deadline_before", "Deadline by"),
        ("deadline_after", "Deadline from"),
    )
    advanced_filter_keys = {
        "industry",
        "region",
        "district",
        "min_salary",
        "max_salary",
        "skill",
        "deadline_before",
        "deadline_after",
    }
    active_filters = []
    for key, label in filter_labels:
        value = filters[key]
        if not value:
            continue
        display_value = value
        if key in {"employment_type", "work_arrangement"}:
            display_value = value.replace("_", " ").title()
        elif key in {"min_salary", "max_salary"}:
            display_value = f"GH₵ {value}"
        remaining_filters = {
            filter_key: filter_value
            for filter_key, filter_value in filters.items()
            if filter_key != key and filter_value
        }
        if "per_page" in request.args:
            remaining_filters["per_page"] = per_page
        active_filters.append(
            {
                "label": label,
                "value": display_value,
                "url": url_for("jobs.index", **remaining_filters),
            }
        )

    saved_job_ids = set()
    if jobs is not None and current_user.is_authenticated and jobs.items:
        saved_job_ids = set(
            db.session.scalars(
                select(SavedJob.job_id).where(
                    SavedJob.user_id == current_user.id,
                    SavedJob.job_id.in_([job.id for job in jobs.items]),
                )
            ).all()
        )

    pagination_urls = {}
    if jobs is not None:
        query_values = {
            key: value for key, value in filters.items() if value
        }
        query_values["per_page"] = jobs.per_page
        if jobs.has_prev:
            pagination_urls["previous"] = url_for(
                "jobs.index", page=jobs.prev_num, **query_values
            )
        if jobs.has_next:
            pagination_urls["next"] = url_for(
                "jobs.index", page=jobs.next_num, **query_values
            )

    recommended_jobs = []
    if current_user.is_authenticated:
        from app.recommendations.career_services import recommend_jobs_for_user
        from app.recommendations.core import EngineDisabledError

        try:
            recommended_jobs = recommend_jobs_for_user(
                current_user,
                page=1,
                per_page=4,
            ).items
        except EngineDisabledError:
            recommended_jobs = []

    return {
        "active_filters": active_filters,
        "advanced_filter_count": sum(
            bool(filters[key]) for key in advanced_filter_keys
        ),
        "pagination_urls": pagination_urls,
        "per_page": per_page,
        "saved_job_ids": saved_job_ids,
        "recommended_jobs": recommended_jobs,
    }


def _form_return_url(default):
    candidate = request.form.get("next", "")
    parsed = urlsplit(candidate)
    if (
        candidate.startswith("/")
        and not candidate.startswith("//")
        and not parsed.scheme
        and not parsed.netloc
        and "\\" not in candidate
        and not any(ord(character) < 32 for character in candidate)
    ):
        return candidate
    return default


@jobs_bp.get("/jobs")
def index():
    page = _pagination()
    if page is None:
        abort(400)
    filters = {
        key: request.args.get(key, "")
        for key in (
            "q",
            "employer",
            "employment_type",
            "work_arrangement",
            "industry",
            "region",
            "district",
            "min_salary",
            "max_salary",
            "skill",
            "deadline_before",
            "deadline_after",
        )
    }
    error_message = None
    status_code = 200
    try:
        jobs = search_jobs(
            filters,
            *page,
            user=current_user if current_user.is_authenticated else None,
        )
    except JobError as error:
        jobs = None
        error_message = str(error)
        status_code = error.status_code
    return render_template(
        "jobs/index.html",
        jobs=jobs,
        filters=filters,
        error=error_message,
        employment_types=EMPLOYMENT_TYPES,
        work_arrangements=WORK_ARRANGEMENTS,
        search_return_url=request.full_path.rstrip("?"),
        **_job_directory_context(filters, jobs, page[1]),
    ), status_code


@jobs_bp.get("/jobs/<int:job_id>")
def detail(job_id):
    try:
        job = get_public_job(job_id)
    except JobError as error:
        if error.status_code == 404:
            return render_template("jobs/unavailable.html"), 404
        abort(error.status_code)
    saved = False
    has_applied = False
    if current_user.is_authenticated:
        saved = db.session.scalar(
            select(SavedJob.id).where(
                SavedJob.user_id == current_user.id,
                SavedJob.job_id == job.id,
            )
        ) is not None
        has_applied = db.session.scalar(
            select(JobApplication.id).where(
                JobApplication.applicant_id == current_user.id,
                JobApplication.job_id == job.id,
            )
        ) is not None
    related_jobs = [
        related
        for related in list_public_organization_jobs(job.organization_id, limit=4)
        if related.id != job.id
    ][:3]
    return render_template(
        "jobs/detail.html",
        job=job,
        saved=saved,
        has_applied=has_applied,
        related_jobs=related_jobs,
    )


def _application_page(job, **context):
    values = {
        "job": job,
        "application": None,
        "error": None,
        "cover_letter": "",
        "field_errors": {},
        "upload_error": False,
        "max_document_bytes": current_app.config["MAX_RECRUITMENT_DOCUMENT_BYTES"],
        "applicant_profile": current_user.professional_profile,
    }
    values.update(context)
    return render_template("jobs/applications/submit.html", **values)


@jobs_bp.route("/jobs/<int:job_id>/apply", methods=["GET", "POST"])
@login_required
def apply(job_id):
    try:
        job = get_public_job(job_id)
    except JobError as error:
        if error.status_code == 404:
            return render_template("jobs/unavailable.html"), 404
        abort(error.status_code)

    if request.method == "GET":
        application = db.session.scalar(
            select(JobApplication).where(
                JobApplication.applicant_id == current_user.id,
                JobApplication.job_id == job.id,
            )
        )
        if application is not None:
            return _application_page(job, application=application)

    if request.method == "POST":
        if request.form.get("confirmed") != "1":
            return _application_page(
                job,
                error="Review the application details before final submission.",
                cover_letter=request.form.get("cover_letter", ""),
            ), 400
        uploads = []
        for required_document in job.required_documents:
            uploaded = request.files.get(f"required_document_{required_document.id}")
            if uploaded and uploaded.filename:
                uploads.append((required_document.name, uploaded))
        for index, uploaded in enumerate(request.files.getlist("supporting_documents"), start=1):
            if uploaded and uploaded.filename:
                uploads.append((f"Supporting document {index}", uploaded))
        try:
            application = apply_for_job(
                current_user,
                job.id,
                request.form.get("cover_letter"),
                uploads,
            )
        except ApplicationError as error:
            field_errors = {}
            if error.code == "REQUIRED_DOCUMENT_MISSING":
                for document in job.required_documents:
                    uploaded = request.files.get(f"required_document_{document.id}")
                    if document.required and not (uploaded and uploaded.filename):
                        field_errors[f"required_document_{document.id}"] = (
                            "This required document is missing."
                        )
            elif error.code == "FIELD_TOO_LONG" and "Cover letter" in str(error):
                field_errors["cover_letter"] = str(error)

            application = None
            if error.code == "DUPLICATE_APPLICATION":
                application = db.session.scalar(
                    select(JobApplication).where(
                        JobApplication.applicant_id == current_user.id,
                        JobApplication.job_id == job.id,
                    )
                )
            return _application_page(
                job,
                application=application,
                error=str(error),
                cover_letter=request.form.get("cover_letter", ""),
                field_errors=field_errors,
                upload_error=error.code == "INVALID_DOCUMENT",
            ), error.status_code
        flash("Your application was submitted.", "success")
        return redirect(url_for("applications.detail", application_id=application.id))
    return _application_page(job)


@jobs_bp.post("/jobs/<int:job_id>/save")
@login_required
def html_save_job(job_id):
    try:
        save_job(current_user, job_id)
        flash("Job saved.", "success")
    except JobError as error:
        flash(str(error), "danger")
    return redirect(_form_return_url(url_for("jobs.detail", job_id=job_id)))


@jobs_bp.post("/jobs/<int:job_id>/unsave")
@login_required
def html_unsave_job(job_id):
    try:
        unsave_job(current_user, job_id)
        flash("Job removed from saved jobs.", "success")
    except JobError as error:
        flash(str(error), "danger")
    return redirect(_form_return_url(url_for("jobs.saved")))


@jobs_bp.get("/jobs/saved")
@login_required
def saved():
    page = _pagination()
    if page is None:
        abort(400)
    jobs = list_saved_jobs(current_user, *page)
    if jobs.total and jobs.page > jobs.pages:
        return redirect(
            url_for("jobs.saved", page=jobs.pages, per_page=jobs.per_page)
        )

    job_ids = [job.id for job in jobs.items]
    visible_job_ids = public_job_ids(job_ids)
    saved_at_by_job = dict(
        db.session.execute(
            select(SavedJob.job_id, SavedJob.created_at).where(
                SavedJob.user_id == current_user.id,
                SavedJob.job_id.in_(job_ids),
            )
        ).all()
    ) if job_ids else {}
    applied_job_ids = set(
        db.session.scalars(
            select(JobApplication.job_id).where(
                JobApplication.applicant_id == current_user.id,
                JobApplication.job_id.in_(visible_job_ids),
            )
        ).all()
    ) if visible_job_ids else set()

    unavailable_states = {}
    for job in jobs.items:
        if job.id in visible_job_ids:
            continue
        if job.status == "paused":
            unavailable_states[job.id] = "Paused"
        elif job.status == "closed":
            unavailable_states[job.id] = "Closed"
        elif job.status == "archived":
            unavailable_states[job.id] = "Archived"
        elif (
            job.status == "published"
            and job.application_deadline
            and job.application_deadline < date.today()
        ):
            unavailable_states[job.id] = "Expired"
        else:
            unavailable_states[job.id] = "Unavailable"

    completion = profile_completion(get_owner_profile(current_user))
    return render_template(
        "jobs/saved.html",
        jobs=jobs,
        saved_at_by_job=saved_at_by_job,
        visible_job_ids=visible_job_ids,
        unavailable_states=unavailable_states,
        applied_job_ids=applied_job_ids,
        completion=completion,
    )


@jobs_bp.get("/organizations/<int:organization_id>/jobs")
@login_required
def organization_jobs(organization_id):
    page = _pagination()
    if page is None:
        abort(400)

    try:
        organization = get_organization(organization_id, current_user)
    except OrganizationError as error:
        abort(error.status_code)
    membership = get_membership(current_user.id, organization_id)
    if membership is None:
        abort(404)

    can_manage = membership.role in RECRUITMENT_ROLES
    try:
        list_jobs = list_organization_jobs if can_manage else list_member_organization_jobs
        jobs = list_jobs(current_user, organization_id, *page)
    except JobError as error:
        abort(error.status_code)
    if jobs.total and jobs.page > jobs.pages:
        return redirect(
            url_for(
                "jobs.organization_jobs",
                organization_id=organization_id,
                page=jobs.pages,
                per_page=jobs.per_page,
            )
        )

    metrics = None
    application_counts = {}
    expired_jobs_count = 0
    if can_manage:
        try:
            metrics = organization_dashboard_metrics(current_user, organization_id)
        except JobError as error:
            abort(error.status_code)
        expired_jobs_count = db.session.scalar(
            select(func.count(Job.id)).where(
                Job.organization_id == organization_id,
                Job.status == "published",
                Job.application_deadline.is_not(None),
                Job.application_deadline < date.today(),
            )
        ) or 0
        job_ids = [job.id for job in jobs.items]
        if job_ids:
            application_counts = dict(
                db.session.execute(
                    select(JobApplication.job_id, func.count(JobApplication.id))
                    .where(JobApplication.job_id.in_(job_ids))
                    .group_by(JobApplication.job_id)
                ).all()
            )

    effective_job_statuses = {}
    actions_by_job = {}
    for job in jobs.items:
        if (
            job.status == "published"
            and job.application_deadline is not None
            and job.application_deadline < date.today()
        ):
            effective_job_statuses[job.id] = "expired"
        else:
            effective_job_statuses[job.id] = job.status

        actions_by_job[job.id] = (
            sorted(JOB_TRANSITIONS[job.status])
            if can_manage
            else []
        )

    return render_template(
        "jobs/manage.html",
        organization=organization,
        membership=membership,
        jobs=jobs,
        can_manage=can_manage,
        metrics=metrics,
        expired_jobs_count=expired_jobs_count,
        application_counts=application_counts,
        effective_job_statuses=effective_job_statuses,
        actions_by_job=actions_by_job,
    )


@jobs_bp.route("/organizations/<int:organization_id>/jobs/new", methods=["GET", "POST"])
@login_required
def new_job(organization_id):
    organization = db.session.get(Organization, organization_id)
    if organization is None:
        abort(404)
    try:
        require_membership(current_user, organization_id, {"owner", "admin", "recruiter"})
    except OrganizationError as error:
        abort(error.status_code)
    if request.method == "POST":
        try:
            job = create_job(current_user, organization_id, _payload())
        except JobError as error:
            flash(str(error), "danger")
            return _render_job_form(
                organization,
                None,
                request.form.to_dict(),
                _job_form_field_errors(error),
            )
        except ValueError as error:
            if hasattr(error, "status_code"):
                abort(error.status_code)
            raise
        else:
            flash("Job saved as a draft.", "success")
            return redirect(url_for("jobs.edit_job", job_id=job.id))
    return _render_job_form(organization, None)


@jobs_bp.route("/jobs/<int:job_id>/edit", methods=["GET", "POST"])
@login_required
def edit_job(job_id):
    try:
        job = get_managed_job(current_user, job_id)
    except JobError as error:
        abort(error.status_code)
    if request.method == "POST":
        try:
            job = update_job(current_user, job.id, _payload())
        except JobError as error:
            flash(str(error), "danger")
            return _render_job_form(
                job.organization,
                job,
                request.form.to_dict(),
                _job_form_field_errors(error),
            )
        else:
            flash("Job updated.", "success")
            return redirect(url_for("jobs.organization_jobs", organization_id=job.organization_id))
    return _render_job_form(job.organization, job)


@jobs_bp.post("/jobs/<int:job_id>/status/<status>")
@login_required
def html_change_status(job_id, status):
    try:
        job = get_managed_job(current_user, job_id)
    except JobError as error:
        abort(error.status_code)
    try:
        change_job_status(current_user, job_id, status)
        flash(f"Job status changed to {status.replace('_', ' ')}.", "success")
    except JobError as error:
        flash(str(error), "danger")
    return redirect(url_for("jobs.organization_jobs", organization_id=job.organization_id))


@jobs_bp.get("/api/v1/jobs")
def api_search():
    try:
        results = search_jobs(
            request.args.to_dict(),
            **_api_page(),
            user=current_user if current_user.is_authenticated else None,
        )
    except (JobError, TypeError) as error:
        return _api_error(error) if isinstance(error, JobError) else (
            jsonify(error={"code": "INVALID_PAGINATION", "message": str(error)}),
            400,
        )
    return jsonify(
        jobs=[job_summary(job) for job in results.items],
        pagination={
            "page": results.page,
            "per_page": results.per_page,
            "pages": results.pages,
            "total": results.total,
        },
    )


def _api_page():
    page = _pagination()
    if page is None:
        raise JobError("INVALID_PAGINATION", "Page values must be positive integers.")
    return {"page": page[0], "per_page": page[1]}


@jobs_bp.post("/api/v1/jobs")
@login_required
def api_create_job():
    body = _payload()
    try:
        organization_id = int(body.get("organization_id"))
        job = create_job(current_user, organization_id, body)
    except (JobError, OrganizationError) as error:
        return _api_error(error)
    except (TypeError, ValueError):
        return jsonify(error={"code": "INVALID_ORGANIZATION", "message": "A valid organization_id is required."}), 400
    return jsonify(job=job_summary(job, include_private=True)), 201


@jobs_bp.get("/api/v1/jobs/saved")
@login_required
def api_saved_jobs():
    try:
        results = list_saved_jobs(current_user, **_api_page())
    except JobError as error:
        return _api_error(error)
    return jsonify(
        jobs=[job_summary(job) for job in results.items],
        pagination={"page": results.page, "pages": results.pages, "total": results.total},
    )


@jobs_bp.get("/api/v1/jobs/organizations/<int:organization_id>")
@login_required
def api_organization_jobs(organization_id):
    try:
        results = list_organization_jobs(current_user, organization_id, **_api_page())
    except (JobError, ValueError) as error:
        return _api_error(error) if isinstance(error, JobError) or hasattr(error, "code") else (
            jsonify(error={"code": "INVALID_PAGINATION", "message": str(error)}),
            400,
        )
    return jsonify(
        jobs=[job_summary(job, include_private=True) for job in results.items],
        pagination={"page": results.page, "pages": results.pages, "total": results.total},
    )


@jobs_bp.get("/api/v1/jobs/<int:job_id>")
def api_job_detail(job_id):
    try:
        job = get_public_job(job_id)
    except JobError as error:
        return _api_error(error)
    return jsonify(job=job_summary(job))


@jobs_bp.patch("/api/v1/jobs/<int:job_id>")
@jobs_bp.put("/api/v1/jobs/<int:job_id>")
@login_required
def api_update_job(job_id):
    try:
        job = update_job(current_user, job_id, _payload())
    except JobError as error:
        return _api_error(error)
    except ValueError as error:
        if hasattr(error, "code"):
            return _api_error(error)
        raise
    return jsonify(job=job_summary(job, include_private=True))


@jobs_bp.post("/api/v1/jobs/<int:job_id>/status")
@login_required
def api_job_status(job_id):
    status = _payload().get("status")
    try:
        job = change_job_status(current_user, job_id, status)
    except JobError as error:
        return _api_error(error)
    return jsonify(job=job_summary(job, include_private=True))


@jobs_bp.post("/api/v1/jobs/<int:job_id>/save")
@login_required
def api_save_job(job_id):
    try:
        save_job(current_user, job_id)
    except JobError as error:
        return _api_error(error)
    return jsonify(status="saved"), 201


@jobs_bp.delete("/api/v1/jobs/<int:job_id>/save")
@login_required
def api_unsave_job(job_id):
    try:
        unsave_job(current_user, job_id)
    except JobError as error:
        return _api_error(error)
    return jsonify(status="removed")


def _api_document_uploads():
    files = request.files.getlist("documents")
    types = request.form.getlist("document_types")
    if len(files) != len(types):
        raise ApplicationError("INVALID_DOCUMENT", "Each uploaded document needs a document_types value.")
    return list(zip(types, files))


@jobs_bp.post("/api/v1/jobs/<int:job_id>/applications")
@login_required
def api_apply(job_id):
    body = _payload()
    try:
        uploads = _api_document_uploads() if request.files else []
        application = apply_for_job(
            current_user,
            job_id,
            body.get("cover_letter"),
            uploads,
        )
    except (ApplicationError, JobError) as error:
        return _api_error(error)
    from app.applications.services import application_summary

    return jsonify(application=application_summary(application)), 201
