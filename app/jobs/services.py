from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import and_, case, exists, func, not_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.companies.services import (
    OrganizationError,
    RECRUITMENT_ROLES,
    organization_summary,
    require_membership,
)
from app.extensions import db
from app.models.identity import User
from app.models.organizations import Organization
from app.models.professional import (
    District,
    GhanaRegion,
    Industry,
    Locality,
    OpenToWorkItem,
    OpenToWorkPreference,
    ProfessionalProfile,
    Skill,
)
from app.models.recruitment import (
    Job,
    JobApplication,
    JobRequiredDocument,
    JobSkill,
    SavedJob,
)
from app.services.activity_service import (
    RateLimitExceeded,
    consume_rate_limit,
    record_activity,
)
from app.services.notification_service import notify


EMPLOYMENT_TYPES = {
    "full_time",
    "part_time",
    "contract",
    "temporary",
    "internship",
    "apprenticeship",
    "graduate_trainee",
    "freelance",
}
WORK_ARRANGEMENTS = {"on_site", "hybrid", "remote"}
JOB_STATUSES = {"draft", "published", "paused", "closed", "archived"}
JOB_TRANSITIONS = {
    "draft": {"published", "archived"},
    "published": {"paused", "closed", "archived"},
    "paused": {"published", "closed", "archived"},
    "closed": {"archived"},
    "archived": set(),
}


class JobError(ValueError):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _active_user(user):
    if user is None or not user.is_active:
        raise JobError("ACCOUNT_UNAVAILABLE", "An active account is required.", 403)


def _clean(value, label, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise JobError("INVALID_FIELD", f"{label} must be text.")
    value = value.strip()
    if required and not value:
        raise JobError("REQUIRED_FIELD", f"{label} is required.")
    if len(value) > limit:
        raise JobError("FIELD_TOO_LONG", f"{label} must be {limit} characters or fewer.")
    return value or None


def _date_value(value, label):
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as error:
        raise JobError("INVALID_DATE", f"{label} must be an ISO date.") from error


def _integer(value, label, minimum=0, maximum=80):
    if value in (None, ""):
        return None
    try:
        result = int(value)
    except (TypeError, ValueError) as error:
        raise JobError("INVALID_NUMBER", f"{label} must be a whole number.") from error
    if not minimum <= result <= maximum:
        raise JobError("INVALID_NUMBER", f"{label} must be between {minimum} and {maximum}.")
    return result


def _money(value, label):
    if value in (None, ""):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise JobError("INVALID_SALARY", f"{label} must be a valid amount in GH₵.") from error
    if not result.is_finite() or result < 0 or result > Decimal("9999999999.99"):
        raise JobError("INVALID_SALARY", f"{label} must be a non-negative amount in GH₵.")
    return result.quantize(Decimal("0.01"))


def _list_of_names(value, label, maximum=50, item_limit=100):
    if value is None:
        return []
    if isinstance(value, str):
        values = value.split(",")
    elif isinstance(value, (list, tuple)):
        values = value
    else:
        raise JobError("INVALID_FIELD", f"{label} must be a list of text values.")
    if len(values) > maximum:
        raise JobError("TOO_MANY_VALUES", f"{label} can contain at most {maximum} values.")
    result = []
    seen = set()
    for raw in values:
        if isinstance(raw, str) and not raw.strip():
            continue
        item = _clean(raw, label, item_limit, required=True)
        key = item.casefold()
        if key not in seen:
            result.append(item)
            seen.add(key)
    return result


def _current_fields(job):
    return {
        "title": job.title,
        "description": job.description,
        "responsibilities": job.responsibilities,
        "qualifications": job.qualifications,
        "experience_description": job.experience_description,
        "min_experience_years": job.min_experience_years,
        "max_experience_years": job.max_experience_years,
        "employment_type": job.employment_type,
        "work_arrangement": job.work_arrangement,
        "location": job.location,
        "industry_id": job.industry_id,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "salary_visible": job.salary_visible,
        "application_deadline": job.application_deadline,
        "application_instructions": job.application_instructions,
        "region_code": job.region.code if job.region else None,
        "district_id": job.district_id,
    }


def _normalize_job(payload, current=None):
    current = current or {}
    title = _clean(payload.get("title", current.get("title")), "Job title", 180, required=True)
    description = _clean(
        payload.get("description", current.get("description")),
        "Job description",
        30000,
        required=True,
    )
    employment_type = payload.get("employment_type", current.get("employment_type"))
    if employment_type not in EMPLOYMENT_TYPES:
        raise JobError("INVALID_EMPLOYMENT_TYPE", "Select a supported employment type.")
    work_arrangement = payload.get("work_arrangement", current.get("work_arrangement"))
    if work_arrangement not in WORK_ARRANGEMENTS:
        raise JobError("INVALID_WORK_ARRANGEMENT", "Select a supported work arrangement.")
    industry_id = payload.get("industry_id", current.get("industry_id"))
    if industry_id not in (None, ""):
        try:
            industry_id = int(industry_id)
        except (TypeError, ValueError) as error:
            raise JobError("INVALID_INDUSTRY", "Select a valid industry.") from error
        if db.session.get(Industry, industry_id) is None:
            raise JobError("INVALID_INDUSTRY", "Select a valid industry.")
    else:
        industry_id = None
    region_code = payload.get("region_code", current.get("region_code"))
    district_id = payload.get("district_id", current.get("district_id"))
    region = None
    district = None
    if region_code not in (None, ""):
        region = db.session.scalar(
            select(GhanaRegion).where(GhanaRegion.code == str(region_code).strip().upper())
        )
        if region is None:
            raise JobError("INVALID_REGION", "Select a supported Ghana region.")
    if district_id not in (None, ""):
        if region is None:
            raise JobError("INVALID_DISTRICT", "Select a region before a district.")
        try:
            district_id = int(district_id)
        except (TypeError, ValueError) as error:
            raise JobError("INVALID_DISTRICT", "Select a valid district.") from error
        district = db.session.scalar(
            select(District).where(District.id == district_id, District.region_id == region.id)
        )
        if district is None:
            raise JobError("INVALID_DISTRICT", "Select a district in the chosen region.")
    salary_min = _money(payload.get("salary_min", current.get("salary_min")), "Minimum salary")
    salary_max = _money(payload.get("salary_max", current.get("salary_max")), "Maximum salary")
    if salary_min is not None and salary_max is not None and salary_max < salary_min:
        raise JobError("INVALID_SALARY_RANGE", "Maximum salary must not be less than minimum salary.")
    min_experience = _integer(
        payload.get("min_experience_years", current.get("min_experience_years")),
        "Minimum experience",
    )
    max_experience = _integer(
        payload.get("max_experience_years", current.get("max_experience_years")),
        "Maximum experience",
    )
    if (
        min_experience is not None
        and max_experience is not None
        and max_experience < min_experience
    ):
        raise JobError("INVALID_EXPERIENCE_RANGE", "Maximum experience must not be less than minimum.")
    salary_visible = payload.get("salary_visible", current.get("salary_visible", False))
    if isinstance(salary_visible, str):
        salary_visible = salary_visible.casefold() in {"true", "1", "yes", "on"}
    if not isinstance(salary_visible, bool):
        raise JobError("INVALID_SALARY_VISIBILITY", "Salary visibility must be a boolean.")
    fields = {
        "title": title,
        "description": description,
        "responsibilities": _clean(payload.get("responsibilities", current.get("responsibilities")), "Responsibilities", 20000),
        "qualifications": _clean(payload.get("qualifications", current.get("qualifications")), "Qualifications", 20000),
        "experience_description": _clean(
            payload.get("experience_description", current.get("experience_description")),
            "Experience requirements",
            500,
        ),
        "min_experience_years": min_experience,
        "max_experience_years": max_experience,
        "employment_type": employment_type,
        "work_arrangement": work_arrangement,
        "location": _clean(payload.get("location", current.get("location")), "Location", 160),
        "industry_id": industry_id,
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_visible": salary_visible,
        "application_deadline": _date_value(
            payload.get("application_deadline", current.get("application_deadline")),
            "Application deadline",
        ),
        "application_instructions": _clean(
            payload.get("application_instructions", current.get("application_instructions")),
            "Application instructions",
            10000,
        ),
        "region_id": region.id if region else None,
        "district_id": district.id if district else None,
    }
    skills = _list_of_names(payload["skills"], "Skills") if "skills" in payload else None
    documents = (
        _list_of_names(payload["required_documents"], "Required documents", item_limit=120)
        if "required_documents" in payload
        else None
    )
    return fields, skills, documents


def _get_or_create_skill(name):
    normalized = name.casefold()
    skill = db.session.scalar(select(Skill).where(Skill.normalized_name == normalized))
    if skill is not None:
        return skill
    try:
        with db.session.begin_nested():
            skill = Skill(name=name, normalized_name=normalized)
            db.session.add(skill)
            db.session.flush()
    except IntegrityError:
        skill = db.session.scalar(select(Skill).where(Skill.normalized_name == normalized))
        if skill is None:
            raise
    return skill


def _replace_job_relations(job, skills, documents):
    if skills is not None:
        desired_skills = {name.casefold(): name for name in skills}
        existing_skills = {
            entry.skill.normalized_name: entry
            for entry in job.skills
        }
        for normalized_name, entry in existing_skills.items():
            if normalized_name not in desired_skills:
                job.skills.remove(entry)
        for normalized_name, name in desired_skills.items():
            if normalized_name not in existing_skills:
                job.skills.append(JobSkill(skill=_get_or_create_skill(name)))
    if documents is not None:
        desired_documents = {name.casefold(): name for name in documents}
        existing_documents = {
            document.normalized_name: document
            for document in job.required_documents
        }
        for normalized_name, document in existing_documents.items():
            if normalized_name not in desired_documents:
                job.required_documents.remove(document)
        for normalized_name, name in desired_documents.items():
            if normalized_name in existing_documents:
                existing_documents[normalized_name].name = name
                existing_documents[normalized_name].required = True
            else:
                job.required_documents.append(
                    JobRequiredDocument(
                        name=name,
                        normalized_name=normalized_name,
                        required=True,
                    )
                )


def create_job(actor, organization_id, payload):
    _active_user(actor)
    if not isinstance(payload, dict):
        raise JobError("INVALID_PAYLOAD", "Job details are required.")
    require_membership(actor, organization_id, RECRUITMENT_ROLES)
    fields, skills, documents = _normalize_job(payload)
    job = Job(
        organization_id=organization_id,
        created_by_id=actor.id,
        **fields,
    )
    db.session.add(job)
    _replace_job_relations(job, skills or [], documents or [])
    try:
        db.session.flush()
        record_activity(actor.id, "job_created", "job", job.id)
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise JobError("JOB_CONSTRAINT", "Job details violate a database constraint.", 400) from error
    return job


def get_public_job(job_id):
    job = db.session.scalar(
        select(Job)
        .join(Organization)
        .where(Job.id == job_id, *_visible_job_conditions())
    )
    if job is None:
        raise JobError("JOB_NOT_FOUND", "Job not found.", 404)
    return job


def get_managed_job(actor, job_id):
    _active_user(actor)
    job = db.session.get(Job, job_id)
    if job is None:
        raise JobError("JOB_NOT_FOUND", "Job not found.", 404)
    try:
        require_membership(actor, job.organization_id, RECRUITMENT_ROLES)
    except OrganizationError as error:
        raise JobError(error.code, str(error), error.status_code) from error
    return job


def update_job(actor, job_id, payload):
    job = get_managed_job(actor, job_id)
    if not isinstance(payload, dict):
        raise JobError("INVALID_PAYLOAD", "Job details are required.")
    fields, skills, documents = _normalize_job(payload, _current_fields(job))
    for key, value in fields.items():
        setattr(job, key, value)
    _replace_job_relations(job, skills, documents)
    record_activity(actor.id, "job_updated", "job", job.id)
    try:
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise JobError("JOB_CONSTRAINT", "Job details violate a database constraint.", 400) from error
    return job


def _application_open(job):
    return (
        job.status == "published"
        and (job.application_deadline is None or job.application_deadline >= date.today())
        and job.organization.visibility == "public"
    )


def _notify_open_to_work_matches(job, actor_id):
    preference_id = OpenToWorkPreference.id
    title_value = job.title.casefold()
    title_match = exists(
        select(OpenToWorkItem.id).where(
            OpenToWorkItem.preference_id == preference_id,
            OpenToWorkItem.kind == "job_title",
            or_(
                OpenToWorkItem.normalized_value == title_value,
                func.lower(job.title).contains(OpenToWorkItem.normalized_value),
                OpenToWorkItem.normalized_value.contains(title_value),
            ),
        )
    )
    has_location = exists(
        select(OpenToWorkItem.id).where(
            OpenToWorkItem.preference_id == preference_id,
            OpenToWorkItem.kind == "location",
        )
    )
    location_values = {
        value.casefold()
        for value in (
            job.location,
            job.region.name if job.region is not None else None,
            job.district.name if job.district is not None else None,
        )
        if value
    }
    location_match_conditions = []
    if job.location:
        location_match_conditions.append(
            func.lower(job.location).contains(OpenToWorkItem.normalized_value)
        )
    if location_values:
        location_match_conditions.append(
            OpenToWorkItem.normalized_value.in_(location_values)
        )
    location_match = (
        exists(
            select(OpenToWorkItem.id).where(
                OpenToWorkItem.preference_id == preference_id,
                OpenToWorkItem.kind == "location",
                or_(*location_match_conditions),
            )
        )
        if location_match_conditions
        else False
    )
    has_employment_type = exists(
        select(OpenToWorkItem.id).where(
            OpenToWorkItem.preference_id == preference_id,
            OpenToWorkItem.kind == "employment_type",
        )
    )
    employment_type_match = exists(
        select(OpenToWorkItem.id).where(
            OpenToWorkItem.preference_id == preference_id,
            OpenToWorkItem.kind == "employment_type",
            OpenToWorkItem.normalized_value == job.employment_type.casefold(),
        )
    )
    has_workplace = exists(
        select(OpenToWorkItem.id).where(
            OpenToWorkItem.preference_id == preference_id,
            OpenToWorkItem.kind == "workplace",
        )
    )
    workplace_match = exists(
        select(OpenToWorkItem.id).where(
            OpenToWorkItem.preference_id == preference_id,
            OpenToWorkItem.kind == "workplace",
            OpenToWorkItem.normalized_value == job.work_arrangement.casefold(),
        )
    )
    matching_users = db.session.scalars(
        select(ProfessionalProfile.user_id)
        .join(User, User.id == ProfessionalProfile.user_id)
        .join(
            OpenToWorkPreference,
            OpenToWorkPreference.profile_id == ProfessionalProfile.id,
        )
        .where(
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
            title_match,
            or_(not_(has_location), location_match),
            or_(not_(has_employment_type), employment_type_match),
            or_(not_(has_workplace), workplace_match),
        )
        .distinct()
    ).all()
    for recipient_id in matching_users:
        notify(
            recipient_id,
            actor_id,
            "job_recommended",
            "job",
            job.id,
            f"A new job matches your Open to Work preferences: {job.title}.",
            dedupe_key=f"open-to-work-job:{job.id}:user:{recipient_id}",
        )


def change_job_status(actor, job_id, new_status):
    job = get_managed_job(actor, job_id)
    if new_status not in JOB_STATUSES:
        raise JobError("INVALID_JOB_STATUS", "Select a supported job status.")
    if new_status not in JOB_TRANSITIONS[job.status]:
        raise JobError("INVALID_JOB_TRANSITION", "That job status transition is not allowed.", 409)
    if new_status == "published":
        if job.application_deadline is not None and job.application_deadline < date.today():
            raise JobError("JOB_DEADLINE_PASSED", "A job with a past deadline cannot be published.", 409)
        if job.organization.visibility != "public":
            raise JobError("ORGANIZATION_NOT_PUBLIC", "Make the organization public before publishing jobs.", 409)
        if not job.published_at:
            job.published_at = datetime.now(timezone.utc)
    if new_status == "closed":
        job.closed_at = datetime.now(timezone.utc)
    job.status = new_status
    if new_status == "published":
        _notify_open_to_work_matches(job, actor.id)
    record_activity(actor.id, "job_status_changed", "job", job.id, {"status": new_status})
    if new_status == "closed":
        applications = db.session.scalars(
            select(JobApplication).where(JobApplication.job_id == job.id)
        ).all()
        for application in applications:
            notify(
                application.applicant_id,
                actor.id,
                "job_closed",
                "job",
                job.id,
                f"The job '{job.title}' has closed.",
                dedupe_key=f"job-closed:{job.id}:application:{application.id}",
            )
    db.session.commit()
    return job


def _visible_job_conditions():
    return (
        Job.status == "published",
        or_(Job.application_deadline.is_(None), Job.application_deadline >= date.today()),
        Organization.visibility == "public",
    )


def _search_pattern(value):
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_recent_public_job_publications(limit=5):
    limit = max(1, min(50, int(limit)))
    return db.session.execute(
        select(Job.id, Job.title, Job.published_at)
        .join(Organization)
        .where(*_visible_job_conditions(), Job.published_at.is_not(None))
        .order_by(Job.published_at.desc(), Job.id.desc())
        .limit(limit)
    ).all()


def search_jobs(filters=None, page=1, per_page=20, *, user=None):
    filters = filters or {}
    if not isinstance(filters, dict):
        raise JobError("INVALID_FILTERS", "Search filters must be an object.")
    for key, value in filters.items():
        if value is not None and not isinstance(value, (str, int, float, Decimal)):
            raise JobError("INVALID_FILTER", f"{key} is not a valid search filter.")
        if isinstance(value, str) and len(value) > 120:
            raise JobError("INVALID_FILTER", f"{key} must be 120 characters or fewer.")
    query = (
        select(Job)
        .options(
            selectinload(Job.organization).selectinload(Organization.industry),
            selectinload(Job.organization).selectinload(Organization.region),
            selectinload(Job.organization).selectinload(Organization.district),
            selectinload(Job.organization).selectinload(Organization.locality),
            selectinload(Job.industry),
            selectinload(Job.region),
            selectinload(Job.district),
            selectinload(Job.skills).selectinload(JobSkill.skill),
        )
        .join(Organization)
        .where(*_visible_job_conditions())
    )
    term = (filters.get("q") or "").strip()
    if term:
        pattern = _search_pattern(term)
        query = query.where(
            or_(
                Job.title.ilike(pattern, escape="\\"),
                Job.description.ilike(pattern, escape="\\"),
                Job.responsibilities.ilike(pattern, escape="\\"),
                Job.qualifications.ilike(pattern, escape="\\"),
                Job.experience_description.ilike(pattern, escape="\\"),
                Organization.name.ilike(pattern, escape="\\"),
                Job.industry.has(Industry.name.ilike(pattern, escape="\\")),
                Job.location.ilike(pattern, escape="\\"),
                Job.region.has(GhanaRegion.name.ilike(pattern, escape="\\")),
                Job.district.has(District.name.ilike(pattern, escape="\\")),
                Organization.region.has(GhanaRegion.name.ilike(pattern, escape="\\")),
                Organization.district.has(District.name.ilike(pattern, escape="\\")),
                Organization.locality.has(Locality.name.ilike(pattern, escape="\\")),
                exists(
                    select(JobSkill.id)
                    .join(Skill, JobSkill.skill_id == Skill.id)
                    .where(
                        JobSkill.job_id == Job.id,
                        Skill.name.ilike(pattern, escape="\\"),
                    )
                ),
            )
        )
    employer = (filters.get("employer") or "").strip()
    if employer:
        query = query.where(Organization.name.ilike(f"%{employer}%"))
    employment_type = filters.get("employment_type")
    if employment_type:
        if employment_type not in EMPLOYMENT_TYPES:
            raise JobError("INVALID_EMPLOYMENT_TYPE", "Select a supported employment type.")
        query = query.where(Job.employment_type == employment_type)
    work_arrangement = filters.get("work_arrangement")
    if work_arrangement:
        if work_arrangement not in WORK_ARRANGEMENTS:
            raise JobError("INVALID_WORK_ARRANGEMENT", "Select a supported work arrangement.")
        query = query.where(Job.work_arrangement == work_arrangement)
    industry = filters.get("industry")
    if industry:
        query = query.join(Industry, Job.industry_id == Industry.id).where(
            Industry.name.ilike(f"%{industry}%")
        )
    region_code = filters.get("region")
    if region_code:
        query = query.join(GhanaRegion, Job.region_id == GhanaRegion.id).where(
            or_(
                GhanaRegion.code.ilike(str(region_code)),
                GhanaRegion.name.ilike(f"%{region_code}%"),
            )
        )
    district = filters.get("district")
    if district:
        if str(district).isdigit():
            query = query.where(Job.district_id == int(district))
        else:
            query = query.join(
                District,
                and_(Job.district_id == District.id, Job.region_id == District.region_id),
            ).where(District.name.ilike(f"%{district}%"))
    min_salary = _money(filters.get("min_salary"), "Minimum salary")
    max_salary = _money(filters.get("max_salary"), "Maximum salary")
    if min_salary is not None:
        query = query.where(Job.salary_visible.is_(True), Job.salary_max >= min_salary)
    if max_salary is not None:
        query = query.where(
            Job.salary_visible.is_(True),
            or_(Job.salary_min.is_(None), Job.salary_min <= max_salary),
        )
    skill = (filters.get("skill") or "").strip()
    if skill:
        query = query.where(
            exists(
                select(JobSkill.id)
                .join(Skill, JobSkill.skill_id == Skill.id)
                .where(JobSkill.job_id == Job.id, Skill.name.ilike(_search_pattern(skill), escape="\\"))
            )
        )
    location = (filters.get("location") or "").strip()
    if location:
        pattern = _search_pattern(location)
        query = query.where(
            or_(
                Job.location.ilike(pattern, escape="\\"),
                Job.region.has(GhanaRegion.name.ilike(pattern, escape="\\")),
                Job.district.has(District.name.ilike(pattern, escape="\\")),
                Organization.country_code.ilike(pattern, escape="\\"),
                Organization.region.has(GhanaRegion.name.ilike(pattern, escape="\\")),
                Organization.district.has(District.name.ilike(pattern, escape="\\")),
                Organization.locality.has(Locality.name.ilike(pattern, escape="\\")),
            )
        )
    experience_level = filters.get("experience_level")
    if experience_level:
        experience_ranges = {
            "entry": (0, 2),
            "mid": (3, 5),
            "senior": (6, None),
        }
        if experience_level not in experience_ranges:
            raise JobError("INVALID_EXPERIENCE_LEVEL", "Select a supported experience level.")
        minimum, maximum = experience_ranges[experience_level]
        query = query.where(
            or_(
                Job.min_experience_years.is_not(None),
                Job.max_experience_years.is_not(None),
            )
        )
        if maximum is not None:
            query = query.where(
                or_(Job.min_experience_years.is_(None), Job.min_experience_years <= maximum)
            )
        query = query.where(
            or_(Job.max_experience_years.is_(None), Job.max_experience_years >= minimum)
        )
    deadline_before = _date_value(filters.get("deadline_before"), "Deadline")
    if deadline_before:
        query = query.where(
            Job.application_deadline.is_not(None),
            Job.application_deadline <= deadline_before,
        )
    deadline_after = _date_value(filters.get("deadline_after"), "Deadline")
    if deadline_after:
        query = query.where(
            Job.application_deadline.is_not(None),
            Job.application_deadline >= deadline_after,
        )
    relevance = (
        case(
            (Job.title.ilike(_search_pattern(term), escape="\\"), 0),
            (Organization.name.ilike(_search_pattern(term), escape="\\"), 1),
            else_=2,
        )
        if term
        else None
    )
    order_by = (
        [relevance, Job.published_at.desc(), Job.id.desc()]
        if relevance is not None
        else [Job.published_at.desc(), Job.id.desc()]
    )
    if isinstance(user, User) and user.is_active:
        open_to_work = db.session.scalar(
            select(OpenToWorkPreference)
            .join(ProfessionalProfile)
            .where(ProfessionalProfile.user_id == user.id)
            .options(selectinload(OpenToWorkPreference.items))
        )
        if open_to_work is not None:
            title_matches = [
                Job.title.ilike(f"%{item.value}%")
                for item in open_to_work.items
                if item.kind == "job_title"
            ]
            location_matches = []
            for item in open_to_work.items:
                if item.kind != "location":
                    continue
                pattern = f"%{item.value}%"
                location_matches.extend(
                    [
                        Job.location.ilike(pattern),
                        Job.region.has(GhanaRegion.name.ilike(pattern)),
                        Job.district.has(District.name.ilike(pattern)),
                    ]
                )
            work_matches = [
                Job.employment_type == item.value
                for item in open_to_work.items
                if item.kind == "employment_type"
            ] + [
                Job.work_arrangement == item.value
                for item in open_to_work.items
                if item.kind == "workplace"
            ]
            priority = case(
                (or_(*title_matches), 0) if title_matches else (False, 3),
                (or_(*work_matches), 1) if work_matches else (False, 3),
                (or_(*location_matches), 2) if location_matches else (False, 3),
                else_=3,
            )
            order_by = [priority]
            if relevance is not None:
                order_by.append(relevance)
            order_by.extend([Job.published_at.desc(), Job.id.desc()])
    try:
        page = max(1, int(page))
        per_page = max(1, min(50, int(per_page)))
    except (TypeError, ValueError) as error:
        raise JobError("INVALID_PAGINATION", "Page values must be positive integers.") from error
    return db.paginate(
        query.order_by(*order_by),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def list_organization_jobs(actor, organization_id, page=1, per_page=20):
    try:
        require_membership(actor, organization_id, RECRUITMENT_ROLES)
    except OrganizationError as error:
        raise JobError(error.code, str(error), error.status_code) from error
    return db.paginate(
        select(Job)
        .where(Job.organization_id == organization_id)
        .order_by(Job.created_at.desc(), Job.id.desc()),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def list_member_organization_jobs(user, organization_id, page=1, per_page=20):
    _active_user(user)
    try:
        require_membership(user, organization_id)
    except OrganizationError as error:
        raise JobError(error.code, str(error), error.status_code) from error
    return db.paginate(
        select(Job)
        .join(Organization)
        .where(
            Job.organization_id == organization_id,
            *_visible_job_conditions(),
        )
        .order_by(Job.created_at.desc(), Job.id.desc()),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def organization_dashboard_metrics(actor, organization_id):
    try:
        require_membership(actor, organization_id, RECRUITMENT_ROLES)
    except OrganizationError as error:
        raise JobError(error.code, str(error), error.status_code) from error

    job_counts = dict(
        db.session.execute(
            select(Job.status, func.count(Job.id))
            .where(Job.organization_id == organization_id)
            .group_by(Job.status)
        ).all()
    )
    application_counts = dict(
        db.session.execute(
            select(JobApplication.status, func.count(JobApplication.id))
            .join(Job, Job.id == JobApplication.job_id)
            .where(Job.organization_id == organization_id)
            .group_by(JobApplication.status)
        ).all()
    )
    return {
        "jobs": {status: job_counts.get(status, 0) for status in JOB_STATUSES},
        "applications_total": sum(application_counts.values()),
        "applications_pending": application_counts.get("submitted", 0),
    }


def list_public_organization_jobs(organization_id, limit=20):
    return db.session.scalars(
        select(Job)
        .join(Organization)
        .where(
            Job.organization_id == organization_id,
            *_visible_job_conditions(),
        )
        .order_by(Job.published_at.desc(), Job.id.desc())
        .limit(max(1, min(int(limit), 50)))
    ).all()


def save_job(user, job_id):
    _active_user(user)
    job = get_public_job(job_id)
    saved = SavedJob(user_id=user.id, job_id=job.id)
    db.session.add(saved)
    try:
        db.session.flush()
        record_activity(user.id, "job_saved", "job", job.id)
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise JobError("JOB_ALREADY_SAVED", "You have already saved this job.", 409) from error
    return saved


def unsave_job(user, job_id):
    _active_user(user)
    saved = db.session.scalar(
        select(SavedJob).where(SavedJob.user_id == user.id, SavedJob.job_id == job_id)
    )
    if saved is None:
        raise JobError("SAVED_JOB_NOT_FOUND", "Saved job not found.", 404)
    db.session.delete(saved)
    record_activity(user.id, "job_unsaved", "job", job_id)
    db.session.commit()


def list_saved_jobs(user, page=1, per_page=20):
    _active_user(user)
    return db.paginate(
        select(Job)
        .options(
            selectinload(Job.organization),
            selectinload(Job.region),
            selectinload(Job.district),
        )
        .join(SavedJob, SavedJob.job_id == Job.id)
        .join(Organization)
        .where(
            SavedJob.user_id == user.id,
            Organization.visibility == "public",
        )
        .order_by(SavedJob.created_at.desc(), SavedJob.id.desc()),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def public_job_ids(job_ids):
    if not job_ids:
        return set()
    return set(
        db.session.scalars(
            select(Job.id)
            .join(Organization)
            .where(Job.id.in_(job_ids), *_visible_job_conditions())
        ).all()
    )


def job_summary(job, include_private=False):
    return {
        "id": job.id,
        "title": job.title,
        "description": job.description,
        "responsibilities": job.responsibilities,
        "qualifications": job.qualifications,
        "experience_description": job.experience_description,
        "min_experience_years": job.min_experience_years,
        "max_experience_years": job.max_experience_years,
        "employment_type": job.employment_type,
        "work_arrangement": job.work_arrangement,
        "location": job.location,
        "region": job.region.name if job.region else None,
        "district": job.district.name if job.district else None,
        "industry": job.industry.name if job.industry else None,
        "salary_min": str(job.salary_min) if job.salary_visible or include_private else None,
        "salary_max": str(job.salary_max) if job.salary_visible or include_private else None,
        "salary_visible": job.salary_visible,
        "application_deadline": job.application_deadline.isoformat() if job.application_deadline else None,
        "application_instructions": job.application_instructions,
        "status": job.status,
        "published_at": job.published_at.isoformat() if job.published_at else None,
        "closed_at": job.closed_at.isoformat() if job.closed_at else None,
        "organization": organization_summary(job.organization),
        "skills": [association.skill.name for association in job.skills],
        "required_documents": [
            {"name": item.name, "required": item.required}
            for item in job.required_documents
        ],
    }
