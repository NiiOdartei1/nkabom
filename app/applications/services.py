from datetime import datetime, timezone

from flask import current_app
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.companies.services import OrganizationError, RECRUITMENT_ROLES, require_membership
from app.extensions import db
from app.jobs.services import _active_user, get_managed_job, get_public_job
from app.models.organizations import OrganizationMembership
from app.models.recruitment import (
    ApplicationDocument,
    ApplicationNote,
    ApplicationStatusHistory,
    JobApplication,
)
from app.services.activity_service import (
    RateLimitExceeded,
    consume_rate_limit,
    record_activity,
)
from app.services.media_service import (
    MediaValidationError,
    delete_media,
    open_media,
    store_private_document,
)
from app.services.notification_service import notify


APPLICATION_TRANSITIONS = {
    "submitted": {"under_review", "rejected"},
    "under_review": {"shortlisted", "interview", "offered", "hired", "rejected"},
    "shortlisted": {"interview", "offered", "hired", "rejected"},
    "interview": {"offered", "hired", "rejected"},
    "offered": {"hired", "rejected"},
    "hired": set(),
    "rejected": set(),
    "withdrawn": set(),
}
APPLICANT_WITHDRAWABLE_STATUSES = {"submitted", "under_review", "shortlisted", "interview", "offered"}


class ApplicationError(ValueError):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _clean(value, label, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApplicationError("INVALID_FIELD", f"{label} must be text.")
    value = value.strip()
    if required and not value:
        raise ApplicationError("REQUIRED_FIELD", f"{label} is required.")
    if len(value) > limit:
        raise ApplicationError("FIELD_TOO_LONG", f"{label} must be {limit} characters or fewer.")
    return value or None


def _application_rate_limit(user):
    try:
        consume_rate_limit(
            user,
            "job_application",
            current_app.config.get("RATE_LIMIT_JOB_APPLICATIONS", 5),
            3600,
        )
    except RateLimitExceeded as error:
        raise ApplicationError("RATE_LIMITED", str(error), 429) from error


def _document_uploads(uploads):
    if uploads is None:
        return []
    result = []
    seen = set()
    for item in uploads:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            raise ApplicationError("INVALID_DOCUMENT", "Each document needs a type and file.")
        document_type, uploaded_file = item
        if not isinstance(document_type, str):
            raise ApplicationError("INVALID_DOCUMENT", "Document type must be text.")
        document_type = _clean(document_type, "Document type", 120, required=True)
        normalized = document_type.casefold()
        if normalized in seen:
            raise ApplicationError("DUPLICATE_DOCUMENT_TYPE", "Upload only one file for each document type.")
        seen.add(normalized)
        result.append((document_type, uploaded_file))
    if len(result) > 10:
        raise ApplicationError("TOO_MANY_DOCUMENTS", "You can upload at most 10 documents.")
    return result


def _job_recruiter_members(job):
    return db.session.scalars(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == job.organization_id,
            OrganizationMembership.active.is_(True),
            OrganizationMembership.role.in_(RECRUITMENT_ROLES),
        )
    ).all()


def _require_recruiter(actor, organization_id):
    try:
        return require_membership(actor, organization_id, RECRUITMENT_ROLES)
    except OrganizationError as error:
        raise ApplicationError(error.code, str(error), error.status_code) from error


def apply_for_job(applicant, job_id, cover_letter=None, document_uploads=None):
    _active_user(applicant)
    _application_rate_limit(applicant)
    job = get_public_job(job_id)
    if db.session.scalar(
        select(JobApplication.id).where(
            JobApplication.job_id == job.id,
            JobApplication.applicant_id == applicant.id,
        )
    ) is not None:
        raise ApplicationError("DUPLICATE_APPLICATION", "You have already applied for this job.", 409)
    cover_letter = _clean(cover_letter, "Cover letter", 10000)
    uploads = _document_uploads(document_uploads)
    submitted_types = {document_type.casefold() for document_type, _ in uploads}
    required_types = {
        document.normalized_name
        for document in job.required_documents
        if document.required
    }
    missing = required_types - submitted_types
    if missing:
        raise ApplicationError(
            "REQUIRED_DOCUMENT_MISSING",
            "Upload all required application documents: " + ", ".join(sorted(missing)) + ".",
        )

    application = JobApplication(
        job_id=job.id,
        applicant_id=applicant.id,
        status="submitted",
        cover_letter=cover_letter,
    )
    stored_keys = []
    committed = False
    try:
        db.session.add(application)
        db.session.flush()
        for document_type, uploaded_file in uploads:
            key, original_name, content_type, size = store_private_document(
                application.id,
                uploaded_file,
            )
            stored_keys.append(key)
            db.session.add(
                ApplicationDocument(
                    application_id=application.id,
                    document_type=document_type,
                    original_name=original_name,
                    storage_key=key,
                    content_type=content_type,
                    size_bytes=size,
                )
            )
        db.session.add(
            ApplicationStatusHistory(
                application_id=application.id,
                actor_id=applicant.id,
                previous_status=None,
                new_status="submitted",
            )
        )
        for membership in _job_recruiter_members(job):
            notify(
                membership.user_id,
                applicant.id,
                "job_application_received",
                "application",
                application.id,
                f"{applicant.full_name} applied for {job.title}.",
                dedupe_key=f"job-application:{application.id}:recipient:{membership.user_id}",
            )
        record_activity(applicant.id, "job_application_submitted", "application", application.id)
        db.session.commit()
        committed = True
    except MediaValidationError as error:
        raise ApplicationError("INVALID_DOCUMENT", str(error)) from error
    except IntegrityError as error:
        raise ApplicationError(
            "DUPLICATE_APPLICATION",
            "You have already applied for this job.",
            409,
        ) from error
    finally:
        if not committed:
            db.session.rollback()
            for key in stored_keys:
                delete_media(key)
    return application


def get_application_access(actor, application_id):
    _active_user(actor)
    application = db.session.get(JobApplication, application_id)
    if application is None:
        raise ApplicationError("APPLICATION_NOT_FOUND", "Application not found.", 404)
    if application.applicant_id == actor.id:
        return application, False
    _require_recruiter(actor, application.job.organization_id)
    return application, True


def list_my_applications(applicant, page=1, per_page=20):
    _active_user(applicant)
    return db.paginate(
        select(JobApplication)
        .where(JobApplication.applicant_id == applicant.id)
        .order_by(JobApplication.submitted_at.desc(), JobApplication.id.desc()),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def list_job_applications(actor, job_id, page=1, per_page=20):
    job = get_managed_job(actor, job_id)
    return db.paginate(
        select(JobApplication)
        .where(JobApplication.job_id == job.id)
        .order_by(JobApplication.submitted_at.desc(), JobApplication.id.desc()),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def withdraw_application(applicant, application_id):
    _active_user(applicant)
    application = db.session.scalar(
        select(JobApplication).where(
            JobApplication.id == application_id,
            JobApplication.applicant_id == applicant.id,
        )
    )
    if application is None:
        raise ApplicationError("APPLICATION_NOT_FOUND", "Application not found.", 404)
    if application.status not in APPLICANT_WITHDRAWABLE_STATUSES:
        raise ApplicationError("INVALID_APPLICATION_TRANSITION", "This application can no longer be withdrawn.", 409)
    previous_status = application.status
    application.status = "withdrawn"
    application.withdrawn_at = datetime.now(timezone.utc)
    db.session.add(
        ApplicationStatusHistory(
            application_id=application.id,
            actor_id=applicant.id,
            previous_status=previous_status,
            new_status="withdrawn",
        )
    )
    for membership in _job_recruiter_members(application.job):
        notify(
            membership.user_id,
            applicant.id,
            "application_withdrawn",
            "application",
            application.id,
            f"{applicant.full_name} withdrew an application for {application.job.title}.",
            dedupe_key=f"application-withdrawn:{application.id}",
        )
    record_activity(applicant.id, "job_application_withdrawn", "application", application.id)
    db.session.commit()
    return application


def update_application_status(actor, application_id, new_status, internal_note=None):
    _active_user(actor)
    application = db.session.get(JobApplication, application_id)
    if application is None:
        raise ApplicationError("APPLICATION_NOT_FOUND", "Application not found.", 404)
    _require_recruiter(actor, application.job.organization_id)
    if new_status not in APPLICATION_TRANSITIONS:
        raise ApplicationError("INVALID_APPLICATION_STATUS", "Select a supported application status.")
    if new_status not in APPLICATION_TRANSITIONS[application.status]:
        raise ApplicationError(
            "INVALID_APPLICATION_TRANSITION",
            "That application status transition is not allowed.",
            409,
        )
    note = _clean(internal_note, "Internal note", 4000)
    previous_status = application.status
    application.status = new_status
    db.session.add(
        ApplicationStatusHistory(
            application_id=application.id,
            actor_id=actor.id,
            previous_status=previous_status,
            new_status=new_status,
        )
    )
    if note:
        db.session.add(
            ApplicationNote(
                application_id=application.id,
                author_id=actor.id,
                content=note,
            )
        )
    notify(
        application.applicant_id,
        actor.id,
        "application_status_changed",
        "application",
        application.id,
        f"Your application for {application.job.title} is now {new_status.replace('_', ' ')}.",
        dedupe_key=f"application-status:{application.id}:{new_status}",
    )
    record_activity(
        actor.id,
        "application_status_changed",
        "application",
        application.id,
        {"from": previous_status, "to": new_status},
    )
    db.session.commit()
    return application


def add_internal_note(actor, application_id, content):
    _active_user(actor)
    application = db.session.get(JobApplication, application_id)
    if application is None:
        raise ApplicationError("APPLICATION_NOT_FOUND", "Application not found.", 404)
    _require_recruiter(actor, application.job.organization_id)
    content = _clean(content, "Internal note", 4000, required=True)
    note = ApplicationNote(
        application_id=application.id,
        author_id=actor.id,
        content=content,
    )
    db.session.add(note)
    record_activity(actor.id, "application_note_added", "application", application.id)
    db.session.commit()
    return note


def application_document(actor, application_id, document_id):
    application, _ = get_application_access(actor, application_id)
    document = db.session.scalar(
        select(ApplicationDocument).where(
            ApplicationDocument.id == document_id,
            ApplicationDocument.application_id == application.id,
        )
    )
    if document is None:
        raise ApplicationError("DOCUMENT_NOT_FOUND", "Application document not found.", 404)
    return document, open_media(document.storage_key)


def application_summary(application, include_internal=False):
    result = {
        "id": application.id,
        "job_id": application.job_id,
        "job_title": application.job.title,
        "organization": application.job.organization.name,
        "applicant": {
            "id": application.applicant_id,
            "full_name": application.applicant.full_name,
            "profile_url": f"/professionals/{application.applicant_id}",
        },
        "status": application.status,
        "cover_letter": application.cover_letter,
        "submitted_at": application.submitted_at.isoformat() if application.submitted_at else None,
        "updated_at": application.updated_at.isoformat() if application.updated_at else None,
        "documents": [
            {
                "id": document.id,
                "document_type": document.document_type,
                "original_name": document.original_name,
                "download_url": (
                    f"/api/v1/applications/{application.id}/documents/{document.id}"
                ),
                "size_bytes": document.size_bytes,
            }
            for document in application.documents
        ],
        "status_history": [
            {
                "previous_status": item.previous_status,
                "new_status": item.new_status,
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in application.status_history
        ],
    }
    if include_internal:
        result["internal_notes"] = [
            {
                "content": note.content,
                "author": note.author.full_name,
                "created_at": note.created_at.isoformat() if note.created_at else None,
            }
            for note in application.internal_notes
        ]
    return result
