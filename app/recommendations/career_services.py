import math
from dataclasses import dataclass
from datetime import date, datetime, timezone

from flask import has_app_context, has_request_context, url_for
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.companies.services import RECRUITMENT_ROLES, require_membership
from app.extensions import db
from app.models.identity import User
from app.models.professional import (
    Certification,
    EducationHistory,
    EmploymentHistory,
    EmploymentPreference,
    OpenToWorkPreference,
    ProfessionalInterest,
    ProfessionalProfile,
    ProfileInterest,
    ProfileSkill,
    Skill,
)
from app.models.recruitment import Job, JobApplication, JobSkill, SavedJob
from app.models.organizations import Organization
from app.recommendations.career_scoring import (
    CareerCandidateSignals,
    CareerJobSignals,
    normalize_career_weights,
    normalize_name,
    score_career_match,
    text_terms,
)
from app.jobs.services import get_managed_job
from app.recommendations.core import (
    IntelligenceError,
    deterministic_rank,
    eligible_public_profile_conditions,
    not_blocked_condition,
    validate_pagination,
)
from app.recommendations.engine_registry import get_engine_weights, require_engine_enabled
from app.recommendations.observability import instrument_engine


MAX_PAGE_SIZE = 50
MAX_PAGE_NUMBER = 1_000_000
MAX_JOB_POOL = 250
MAX_CANDIDATE_POOL = 250


class CareerRecommendationError(IntelligenceError):
    def __init__(self, code, message, status_code=400):
        super().__init__(code, message, status_code)


@dataclass(frozen=True)
class CareerPage:
    items: list[dict]
    page: int
    per_page: int
    total: int
    pages: int
    has_next: bool
    has_prev: bool


def _pagination(page, per_page):
    try:
        return validate_pagination(
            page,
            per_page,
            max_page=MAX_PAGE_NUMBER,
            max_per_page=MAX_PAGE_SIZE,
        )
    except IntelligenceError as error:
        raise CareerRecommendationError(error.code, str(error)) from error


def _estimated_experience_years(profile, rows=None):
    if rows is None:
        rows = db.session.scalars(
            select(EmploymentHistory).where(EmploymentHistory.profile_id == profile.id)
        ).all()
    intervals = []
    today = date.today()
    for item in rows:
        if item.start_date is None:
            continue
        end = item.end_date or (today if item.currently_working else item.start_date)
        if end < item.start_date:
            continue
        intervals.append((item.start_date, end))
    if not intervals:
        return None
    intervals.sort()
    merged = []
    start, end = intervals[0]
    for next_start, next_end in intervals[1:]:
        if next_start <= end:
            end = max(end, next_end)
        else:
            merged.append((start, end))
            start, end = next_start, next_end
    merged.append((start, end))
    days = sum((end - start).days + 1 for start, end in merged)
    return round(days / 365.25, 1)


def _employment_terms(profile, rows=None):
    if rows is None:
        rows = db.session.scalars(
            select(EmploymentHistory.title).where(
                EmploymentHistory.profile_id == profile.id
            )
        ).all()
    else:
        rows = [item.title for item in rows]
    terms = set()
    for title in rows:
        terms.update(text_terms(title))
    return frozenset(terms)


def _education_terms(profile, education_rows=None, certification_rows=None):
    terms = set()
    if profile.show_education:
        if education_rows is None:
            education_rows = db.session.scalars(
                select(EducationHistory).where(
                    EducationHistory.profile_id == profile.id
                )
            ).all()
        for item in education_rows:
            terms.update(text_terms(item.qualification))
            terms.update(text_terms(item.field_of_study))
    if profile.show_certifications:
        if certification_rows is None:
            certification_rows = db.session.scalars(
                select(Certification).where(
                    Certification.profile_id == profile.id
                )
            ).all()
        for item in certification_rows:
            terms.update(text_terms(item.name))
    return frozenset(terms)


def _profile_signals(profile, *, include_open_to_work=True):
    skill_names = None
    if profile.show_skills:
        skill_names = frozenset(
            normalized
            for raw_name in (item.skill.normalized_name for item in profile.skills)
            if (normalized := normalize_name(raw_name)) is not None
        )
    interest_names = frozenset(
        normalized
        for raw_name in (item.interest.normalized_name for item in profile.interests)
        if (normalized := normalize_name(raw_name)) is not None
    )
    preferences = frozenset(
        item.preference for item in profile.employment_preferences
    )
    open_to_work = (
        profile.open_to_work_preference
        if include_open_to_work
        else None
    )
    open_to_work_items = open_to_work.items if open_to_work is not None else ()
    open_to_work_values = {
        kind: frozenset(
            item.normalized_value
            for item in open_to_work_items
            if item.kind == kind
        )
        for kind in ("job_title", "location", "employment_type", "workplace")
    }
    return CareerCandidateSignals(
        skill_names=skill_names,
        years_experience=(
            _estimated_experience_years(profile, profile.employment_history)
            if profile.show_employment
            else None
        ),
        experience_terms=(
            _employment_terms(profile, profile.employment_history)
            if profile.show_employment
            else None
        ),
        industry_id=profile.industry_id,
        preferences=preferences,
        country_code=profile.country_code if profile.show_location else None,
        region_id=profile.region_id if profile.show_location else None,
        district_id=profile.district_id if profile.show_location else None,
        locality_id=profile.locality_id if profile.show_location else None,
        education_terms=(
            _education_terms(
                profile,
                profile.education_history,
                profile.certifications,
            )
            if profile.show_education or profile.show_certifications
            else None
        ),
        interest_names=interest_names,
        open_to_work_titles=open_to_work_values["job_title"],
        open_to_work_locations=open_to_work_values["location"],
        open_to_work_employment_types=open_to_work_values["employment_type"],
        open_to_work_workplaces=open_to_work_values["workplace"],
    )


def _job_signals(job):
    required_skills = frozenset(
        normalized
        for raw_name in (item.skill.normalized_name for item in job.skills)
        if (normalized := normalize_name(raw_name)) is not None
    )
    text = " ".join(
        value
        for value in (
            job.title,
            job.description,
            job.responsibilities,
            job.qualifications,
            job.experience_description,
        )
        if isinstance(value, str)
    )
    return CareerJobSignals(
        required_skill_names=required_skills,
        industry_id=job.industry_id,
        min_experience_years=job.min_experience_years,
        max_experience_years=job.max_experience_years,
        employment_type=job.employment_type,
        work_arrangement=job.work_arrangement,
        country_code="GH",
        region_id=job.region_id,
        district_id=job.district_id,
        locality_id=None,
        text_terms=text_terms(text),
        title=job.title,
        location_names=frozenset(
            value.casefold()
            for value in (job.location, job.region.name if job.region else None, job.district.name if job.district else None)
            if value
        ),
    )


def _career_weights(weights):
    if weights is not None:
        try:
            return normalize_career_weights(weights)
        except ValueError as error:
            raise CareerRecommendationError("INVALID_WEIGHTS", str(error)) from error
    if has_app_context():
        weights = get_engine_weights("career_matching")
    try:
        return normalize_career_weights(weights)
    except ValueError as error:
        raise CareerRecommendationError("INVALID_WEIGHTS", str(error)) from error


def _public_location(profile):
    if not profile.show_location:
        return None
    parts = []
    if profile.locality is not None:
        parts.append(profile.locality.name)
    elif profile.district is not None:
        parts.append(profile.district.name)
    if profile.region is not None:
        parts.append(profile.region.name)
    if parts:
        return ", ".join(parts)
    return profile.country_code or None


@instrument_engine("career_matching")
def recommend_jobs_for_user(user, page=1, per_page=20, weights=None):
    require_engine_enabled("career_matching")
    page, per_page = _pagination(page, per_page)
    weights = _career_weights(weights)
    profile = db.session.scalar(
        select(ProfessionalProfile)
        .where(ProfessionalProfile.user_id == user.id)
        .options(
            selectinload(ProfessionalProfile.region),
            selectinload(ProfessionalProfile.district),
            selectinload(ProfessionalProfile.locality),
            selectinload(ProfessionalProfile.skills).selectinload(ProfileSkill.skill),
            selectinload(ProfessionalProfile.interests).selectinload(ProfileInterest.interest),
            selectinload(ProfessionalProfile.employment_preferences),
            selectinload(ProfessionalProfile.open_to_work_preference).selectinload(
                OpenToWorkPreference.items
            ),
            selectinload(ProfessionalProfile.employment_history),
            selectinload(ProfessionalProfile.education_history),
            selectinload(ProfessionalProfile.certifications),
        )
    )

    query = (
        select(Job)
        .join(Organization, Organization.id == Job.organization_id)
        .where(
            Job.status == "published",
            or_(Job.application_deadline.is_(None), Job.application_deadline >= date.today()),
            Organization.visibility == "public",
            Job.published_at.is_not(None),
        )
        .options(
            selectinload(Job.organization),
            selectinload(Job.industry),
            selectinload(Job.region),
            selectinload(Job.district),
            selectinload(Job.skills).selectinload(JobSkill.skill),
        )
        .order_by(Job.published_at.desc(), Job.id.desc())
        .limit(MAX_JOB_POOL)
    )
    jobs = db.session.scalars(query).all()
    candidate = _profile_signals(profile) if profile is not None else CareerCandidateSignals(
        skill_names=None,
        years_experience=None,
        experience_terms=None,
        industry_id=None,
        preferences=frozenset(),
        country_code=None,
        region_id=None,
        district_id=None,
        locality_id=None,
        education_terms=None,
        interest_names=frozenset(),
    )

    job_ids = [job.id for job in jobs]
    saved_ids = set(
        db.session.scalars(
            select(SavedJob.job_id).where(
                SavedJob.user_id == user.id,
                SavedJob.job_id.in_(job_ids),
            )
        ).all()
    ) if job_ids else set()
    applied_statuses = dict(
        db.session.execute(
            select(JobApplication.job_id, JobApplication.status).where(
                JobApplication.applicant_id == user.id,
                JobApplication.job_id.in_(job_ids),
            )
        ).all()
    ) if job_ids else {}

    scored = []
    for job in jobs:
        result = score_career_match(
            _job_signals(job),
            candidate,
            weights=weights,
        )
        item = {
            "id": job.id,
            "title": job.title,
            "description": job.description,
            "employment_type": job.employment_type,
            "work_arrangement": job.work_arrangement,
            "location": job.location,
            "region": job.region.name if job.region else None,
            "district": job.district.name if job.district else None,
            "industry": job.industry.name if job.industry else None,
            "organization": {
                "id": job.organization.id,
                "name": job.organization.name,
                "slug": job.organization.slug,
            },
            "application_deadline": job.application_deadline.isoformat() if job.application_deadline else None,
            "url": (
                url_for("jobs.detail", job_id=job.id)
                if has_request_context()
                else f"/jobs/{job.id}"
            ),
            "explanation": result.explanation,
            "matched_skills": (
                sorted(
                    {
                        skill.skill.name
                        for skill in job.skills
                        if candidate.skill_names is not None
                        and normalize_name(skill.skill.normalized_name) in candidate.skill_names
                    }
                )
                if candidate.skill_names is not None
                else []
            ),
            "saved": job.id in saved_ids,
            "applied_status": applied_statuses.get(job.id),
        }
        scored.append((item, result.score))
    scored = deterministic_rank(
        scored,
        score=lambda pair: pair[1],
        tie_breakers=(lambda pair: pair[0]["id"],),
    )

    total = len(scored)
    pages = math.ceil(total / per_page) if total else 0
    start = (page - 1) * per_page
    items = [item for item, _ in scored[start:start + per_page]]
    return CareerPage(
        items=items,
        page=page,
        per_page=per_page,
        total=total,
        pages=pages,
        has_next=page < pages,
        has_prev=page > 1 and start < total,
    )


@instrument_engine("career_matching")
def recommend_candidates_for_job(recruiter, job_id, page=1, per_page=20, weights=None):
    require_engine_enabled("career_matching")
    page, per_page = _pagination(page, per_page)
    weights = _career_weights(weights)
    job = get_managed_job(recruiter, job_id)
    job_signals = _job_signals(job)

    query = (
        select(ProfessionalProfile)
        .join(User, User.id == ProfessionalProfile.user_id)
        .where(
            *eligible_public_profile_conditions(ProfessionalProfile, User),
            ProfessionalProfile.user_id != recruiter.id,
        )
        .options(
            selectinload(ProfessionalProfile.user),
            selectinload(ProfessionalProfile.region),
            selectinload(ProfessionalProfile.district),
            selectinload(ProfessionalProfile.locality),
            selectinload(ProfessionalProfile.skills).selectinload(ProfileSkill.skill),
            selectinload(ProfessionalProfile.interests).selectinload(ProfileInterest.interest),
            selectinload(ProfessionalProfile.employment_preferences),
            selectinload(ProfessionalProfile.open_to_work_preference).selectinload(
                OpenToWorkPreference.items
            ),
            selectinload(ProfessionalProfile.employment_history),
            selectinload(ProfessionalProfile.education_history),
            selectinload(ProfessionalProfile.certifications),
        )
    )
    not_blocked = not_blocked_condition(
        recruiter.id,
        ProfessionalProfile.user_id,
    )
    query = query.where(not_blocked)

    profiles = db.session.scalars(
        query.order_by(ProfessionalProfile.updated_at.desc(), ProfessionalProfile.id.asc())
        .limit(MAX_CANDIDATE_POOL)
    ).all()

    scored = []
    seen = set()
    for profile in profiles:
        if profile.user_id in seen:
            continue
        seen.add(profile.user_id)
        preference = profile.open_to_work_preference
        preference_is_visible = (
            preference is not None
            and preference.visibility in {"all_members", "recruiters_only"}
        )
        candidate = _profile_signals(
            profile,
            include_open_to_work=preference_is_visible,
        )
        result = score_career_match(job_signals, candidate, weights=weights)
        item = {
            "id": profile.user_id,
            "full_name": profile.user.full_name,
            "headline": profile.headline,
            "location": _public_location(profile),
            "profile_url": (
                url_for("profiles.public_profile", user_id=profile.user_id)
                if has_request_context()
                else f"/professionals/{profile.user_id}"
            ),
            "profile_photo_url": (
                url_for(
                    "profiles.profile_media",
                    user_id=profile.user_id,
                    slot="profile",
                    filename=profile.profile_photo_key.rsplit("/", 1)[-1],
                )
                if profile.profile_photo_key
                and has_request_context()
                else None
            ),
            "explanation": result.explanation,
        }
        if preference_is_visible:
            preference_values = {
                "job_titles": [],
                "locations": [],
                "workplace_preferences": [],
                "employment_types": [],
                "start_date": preference.start_date,
                "visibility": preference.visibility,
            }
            output_keys = {
                "job_title": "job_titles",
                "location": "locations",
                "workplace": "workplace_preferences",
                "employment_type": "employment_types",
            }
            for preference_item in preference.items:
                preference_values[output_keys[preference_item.kind]].append(
                    preference_item.value
                )
            item["open_to_work"] = preference_values
        scored.append((item, result.score))
    scored = deterministic_rank(
        scored,
        score=lambda pair: pair[1],
        tie_breakers=(lambda pair: pair[0]["id"],),
    )

    total = len(scored)
    pages = math.ceil(total / per_page) if total else 0
    start = (page - 1) * per_page
    items = [item for item, _ in scored[start:start + per_page]]
    return CareerPage(
        items=items,
        page=page,
        per_page=per_page,
        total=total,
        pages=pages,
        has_next=page < pages,
        has_prev=page > 1 and start < total,
    )
