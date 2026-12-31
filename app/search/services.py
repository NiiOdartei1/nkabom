from datetime import date, timedelta

from sqlalchemy import and_, case, exists, false, func, not_, or_, select
from sqlalchemy.orm import joinedload, selectinload

from app.companies.services import OrganizationError, search_public_organizations
from app.extensions import db
from app.models.identity import User
from app.models.professional import (
    District,
    EmploymentHistory,
    EducationHistory,
    GhanaRegion,
    Industry,
    Locality,
    ProfileSkill,
    ProfessionalProfile,
    ProfileInterest,
    ProfessionalInterest,
    Skill,
)
from app.models.networking import UserBlock
from app.models.organizations import Organization
from app.models.recruitment import Job, JobSkill
from app.services.activity_service import RateLimitExceeded, consume_rate_limit
from app.jobs.services import JobError, search_jobs
from app.feed.services import FeedError, search_posts


SEARCH_CATEGORIES = {"all", "people", "jobs", "companies", "posts"}
SEARCH_CATEGORY_ALIASES = {"organizations": "companies"}
EXPERIENCE_FILTERS = {"entry", "mid", "senior"}
GLOBAL_FILTERS = {
    "region",
    "district",
    "industry",
    "skill",
    "location",
    "occupation",
    "experience",
    "employment_type",
    "work_arrangement",
    "experience_level",
    "organization_type",
}


def _pattern(value):
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _validate_text_filters(filters):
    if not isinstance(filters, dict):
        raise SearchError("INVALID_FILTERS", "Search filters must be an object.")
    for key, value in filters.items():
        if value is not None and (not isinstance(value, str) or len(value) > 120):
            raise SearchError(
                "INVALID_FILTER",
                f"{key} must be text of 120 characters or fewer.",
            )


def _consume_search_limit(viewer, action, limit):
    try:
        consume_rate_limit(_search_subject(viewer), action, limit, 60)
    except RateLimitExceeded as error:
        raise SearchError("RATE_LIMITED", str(error), 429) from error


class SearchError(ValueError):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def normalize_search_category(category):
    return SEARCH_CATEGORY_ALIASES.get(category, category)


def _search_subject(viewer):
    if viewer is not None and viewer.is_authenticated:
        return viewer
    return None


def search_people(filters, viewer=None, page=1, per_page=20, *, rate_limit=True):
    _validate_text_filters(filters)
    if rate_limit:
        _consume_search_limit(viewer, "people_search", 60)

    query = (
        select(ProfessionalProfile)
        .options(
            joinedload(ProfessionalProfile.user),
            joinedload(ProfessionalProfile.industry),
            joinedload(ProfessionalProfile.region),
            joinedload(ProfessionalProfile.district),
            joinedload(ProfessionalProfile.locality),
            selectinload(ProfessionalProfile.skills).joinedload(ProfileSkill.skill),
            selectinload(ProfessionalProfile.employment_history),
        )
        .join(User, ProfessionalProfile.user_id == User.id)
        .where(
            ProfessionalProfile.visibility == "public",
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        )
    )
    if viewer is not None and viewer.is_authenticated:
        query = query.where(ProfessionalProfile.user_id != viewer.id)
        blocked = exists(
            select(UserBlock.id).where(
                or_(
                    and_(
                        UserBlock.blocker_id == viewer.id,
                        UserBlock.blocked_id == ProfessionalProfile.user_id,
                    ),
                    and_(
                        UserBlock.blocker_id == ProfessionalProfile.user_id,
                        UserBlock.blocked_id == viewer.id,
                    ),
                )
            )
        )
        query = query.where(not_(blocked))

    term = " ".join((filters.get("q") or "").split())
    relevance = None
    if term:
        pattern = _pattern(term)
        name_match = User.full_name.ilike(pattern, escape="\\")
        headline_match = ProfessionalProfile.headline.ilike(pattern, escape="\\")
        skill_match = and_(
            ProfessionalProfile.show_skills.is_(True),
            exists(
                select(ProfileSkill.id)
                .join(Skill, ProfileSkill.skill_id == Skill.id)
                .where(
                    ProfileSkill.profile_id == ProfessionalProfile.id,
                    Skill.name.ilike(pattern, escape="\\"),
                )
            ),
        )
        employment_match = and_(
            ProfessionalProfile.show_employment.is_(True),
            exists(
                select(EmploymentHistory.id).where(
                    EmploymentHistory.profile_id == ProfessionalProfile.id,
                    or_(
                        EmploymentHistory.title.ilike(pattern, escape="\\"),
                        EmploymentHistory.organization.ilike(pattern, escape="\\"),
                        EmploymentHistory.location.ilike(pattern, escape="\\"),
                        EmploymentHistory.description.ilike(pattern, escape="\\"),
                    ),
                )
            ),
        )
        industry_match = ProfessionalProfile.industry.has(
            Industry.name.ilike(pattern, escape="\\")
        )
        location_match = and_(
            ProfessionalProfile.show_location.is_(True),
            or_(
                ProfessionalProfile.country_code.ilike(pattern, escape="\\"),
                ProfessionalProfile.region.has(
                    GhanaRegion.name.ilike(pattern, escape="\\")
                ),
                ProfessionalProfile.district.has(
                    District.name.ilike(pattern, escape="\\")
                ),
                ProfessionalProfile.locality.has(
                    Locality.name.ilike(pattern, escape="\\")
                ),
            ),
        )
        searchable_fields = [
            name_match,
            headline_match,
            ProfessionalProfile.about.ilike(pattern, escape="\\"),
            industry_match,
            employment_match,
            and_(
                ProfessionalProfile.show_education.is_(True),
                exists(
                    select(EducationHistory.id).where(
                        EducationHistory.profile_id == ProfessionalProfile.id,
                        or_(
                            EducationHistory.institution.ilike(pattern, escape="\\"),
                            EducationHistory.qualification.ilike(pattern, escape="\\"),
                            EducationHistory.field_of_study.ilike(pattern, escape="\\"),
                            EducationHistory.description.ilike(pattern, escape="\\"),
                        ),
                    )
                ),
            ),
            skill_match,
            exists(
                select(ProfileInterest.id)
                .join(
                    ProfessionalInterest,
                    ProfileInterest.interest_id == ProfessionalInterest.id,
                )
                .where(
                    ProfileInterest.profile_id == ProfessionalProfile.id,
                    ProfessionalInterest.name.ilike(pattern, escape="\\"),
                )
            ),
            location_match,
        ]
        query = query.where(or_(*searchable_fields))
        escaped_term = (
            term.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        exact_name_part = (
            or_(
                User.full_name.ilike(f"{escaped_term} %", escape="\\"),
                User.full_name.ilike(f"% {escaped_term}", escape="\\"),
            )
            if " " not in term
            else false()
        )
        relevance = case(
            (
                func.lower(func.trim(User.full_name)) == term.casefold(),
                0,
            ),
            (exact_name_part, 1),
            (name_match, 2),
            (headline_match, 3),
            (skill_match, 4),
            (or_(employment_match, industry_match), 5),
            (location_match, 6),
            else_=7,
        )

    name = (filters.get("name") or "").strip()
    if name:
        query = query.where(User.full_name.ilike(f"%{name}%"))

    headline = (filters.get("headline") or "").strip()
    if headline:
        query = query.where(ProfessionalProfile.headline.ilike(f"%{headline}%"))

    skill = (filters.get("skill") or "").strip()
    if skill:
        query = query.where(ProfessionalProfile.show_skills.is_(True))
        has_skill = exists(
            select(ProfileSkill.id)
            .join(Skill, ProfileSkill.skill_id == Skill.id)
            .where(
                ProfileSkill.profile_id == ProfessionalProfile.id,
                Skill.name.ilike(_pattern(skill), escape="\\"),
            )
        )
        query = query.where(has_skill)

    occupation = (filters.get("occupation") or "").strip()
    if occupation:
        pattern = _pattern(occupation)
        query = query.where(
            or_(
                ProfessionalProfile.headline.ilike(pattern, escape="\\"),
                and_(
                    ProfessionalProfile.show_employment.is_(True),
                    exists(
                        select(EmploymentHistory.id).where(
                            EmploymentHistory.profile_id == ProfessionalProfile.id,
                            EmploymentHistory.title.ilike(pattern, escape="\\"),
                        )
                    ),
                ),
            )
        )

    experience = (filters.get("experience") or "").strip()
    if experience:
        if experience not in EXPERIENCE_FILTERS:
            raise SearchError("INVALID_EXPERIENCE", "Select a supported experience range.")
        earliest_start = (
            select(func.min(EmploymentHistory.start_date))
            .where(EmploymentHistory.profile_id == ProfessionalProfile.id)
            .correlate(ProfessionalProfile)
            .scalar_subquery()
        )
        today = date.today()
        query = query.where(ProfessionalProfile.show_employment.is_(True))
        if experience == "entry":
            query = query.where(
                earliest_start.is_not(None),
                earliest_start <= today,
                earliest_start >= today - timedelta(days=3 * 365),
            )
        elif experience == "mid":
            query = query.where(
                earliest_start <= today - timedelta(days=3 * 365),
                earliest_start >= today - timedelta(days=6 * 365),
            )
        else:
            query = query.where(earliest_start <= today - timedelta(days=6 * 365))

    industry = (filters.get("industry") or "").strip()
    if industry:
        query = query.join(Industry, ProfessionalProfile.industry_id == Industry.id).where(
            Industry.name.ilike(f"%{industry}%")
        )

    region = (filters.get("region") or "").strip()
    if region:
        query = query.where(ProfessionalProfile.show_location.is_(True))
        query = query.join(
            GhanaRegion,
            ProfessionalProfile.region_id == GhanaRegion.id,
        ).where(or_(GhanaRegion.code.ilike(region), GhanaRegion.name.ilike(f"%{region}%")))

    district = (filters.get("district") or "").strip()
    if district:
        query = query.where(ProfessionalProfile.show_location.is_(True))
        query = query.join(
            District,
            and_(
                ProfessionalProfile.district_id == District.id,
                ProfessionalProfile.region_id == District.region_id,
            ),
        ).where(District.name.ilike(f"%{district}%"))

    locality = (filters.get("locality") or "").strip()
    if locality:
        query = query.where(ProfessionalProfile.show_location.is_(True))
        query = query.join(
            Locality,
            and_(
                ProfessionalProfile.locality_id == Locality.id,
                ProfessionalProfile.district_id == Locality.district_id,
            ),
        ).where(Locality.name.ilike(f"%{locality}%"))

    location = (filters.get("location") or "").strip()
    if location:
        query = query.where(ProfessionalProfile.show_location.is_(True))
        pattern = _pattern(location)
        query = query.where(
            or_(
                ProfessionalProfile.country_code.ilike(pattern, escape="\\"),
                ProfessionalProfile.region.has(GhanaRegion.name.ilike(pattern, escape="\\")),
                ProfessionalProfile.district.has(District.name.ilike(pattern, escape="\\")),
                ProfessionalProfile.locality.has(Locality.name.ilike(pattern, escape="\\")),
            )
        )

    if relevance is not None:
        ordering = (relevance, User.full_name.asc(), User.id.asc())
    else:
        ordering = (User.full_name.asc(), User.id.asc())
    page = max(1, min(int(page), 1000000))
    per_page = max(1, min(int(per_page), 50))
    return db.paginate(
        query.order_by(*ordering),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def search_skills(query, *, viewer=None, limit=5):
    term = " ".join((query or "").split())
    if not term:
        return []
    pattern = _pattern(term)
    skills = db.session.scalars(
        select(Skill)
        .where(Skill.name.ilike(pattern, escape="\\"))
        .order_by(
            case(
                (
                    Skill.name.ilike(
                        term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",
                        escape="\\",
                    ),
                    0,
                ),
                else_=1,
            ),
            Skill.name,
        )
        .limit(max(1, min(int(limit), 10)))
    ).all()
    if not skills:
        return []

    skill_ids = [skill.id for skill in skills]
    profile_counts_query = (
        select(ProfileSkill.skill_id, func.count(ProfessionalProfile.id))
        .join(ProfessionalProfile, ProfessionalProfile.id == ProfileSkill.profile_id)
        .join(User, User.id == ProfessionalProfile.user_id)
        .where(
            ProfileSkill.skill_id.in_(skill_ids),
            ProfessionalProfile.visibility == "public",
            ProfessionalProfile.show_skills.is_(True),
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        )
        .group_by(ProfileSkill.skill_id)
    )
    if viewer is not None and viewer.is_authenticated:
        blocked = exists(
            select(UserBlock.id).where(
                or_(
                    and_(
                        UserBlock.blocker_id == viewer.id,
                        UserBlock.blocked_id == ProfessionalProfile.user_id,
                    ),
                    and_(
                        UserBlock.blocker_id == ProfessionalProfile.user_id,
                        UserBlock.blocked_id == viewer.id,
                    ),
                )
            )
        )
        profile_counts_query = profile_counts_query.where(
            ProfessionalProfile.user_id != viewer.id,
            not_(blocked),
        )
    professional_counts = dict(db.session.execute(profile_counts_query).all())
    job_counts = dict(
        db.session.execute(
            select(JobSkill.skill_id, func.count(Job.id))
            .join(Job, Job.id == JobSkill.job_id)
            .join(Organization, Organization.id == Job.organization_id)
            .where(
                JobSkill.skill_id.in_(skill_ids),
                Job.status == "published",
                or_(Job.application_deadline.is_(None), Job.application_deadline >= date.today()),
                Organization.visibility == "public",
            )
            .group_by(JobSkill.skill_id)
        ).all()
    )
    return [
        {
            "id": skill.id,
            "name": skill.name,
            "professional_count": professional_counts.get(skill.id, 0),
            "job_count": job_counts.get(skill.id, 0),
        }
        for skill in skills
    ]


def search_all(
    query,
    *,
    category="all",
    filters=None,
    viewer=None,
    page=1,
    per_page=10,
):
    if filters is None:
        filters = {}
    _validate_text_filters(filters)
    unexpected_filters = set(filters) - GLOBAL_FILTERS
    if unexpected_filters:
        raise SearchError("INVALID_FILTER", "One or more search filters are unsupported.")
    term = (query or "").strip()
    if len(term) > 120:
        raise SearchError("INVALID_QUERY", "Search terms must be 120 characters or fewer.")
    category = normalize_search_category(category)
    if category not in SEARCH_CATEGORIES:
        raise SearchError("INVALID_CATEGORY", "Select a supported search category.")
    if not term and not any(value.strip() for value in filters.values() if value):
        raise SearchError("EMPTY_QUERY", "Enter a search term or choose a filter.")
    if category == "posts" and not term:
        raise SearchError("EMPTY_QUERY", "Enter a term to search posts.")
    _consume_search_limit(viewer, "global_search", 90)
    try:
        page = max(1, min(int(page), 1000000))
        per_page = max(1, min(int(per_page), 50))
    except (TypeError, ValueError) as error:
        raise SearchError("INVALID_PAGINATION", "Page values must be positive integers.") from error

    result = {"people": None, "jobs": None, "companies": None, "posts": None, "skills": []}

    people_filters = {
        key: filters.get(key, "")
        for key in (
            "skill",
            "industry",
            "location",
            "region",
            "district",
            "locality",
            "occupation",
            "experience",
        )
    }
    job_filters = {
        key: filters.get(key, "")
        for key in (
            "industry",
            "region",
            "district",
            "skill",
            "location",
            "employment_type",
            "work_arrangement",
            "experience_level",
        )
    }
    organization_filters = {
        key: filters.get(key, "")
        for key in ("organization_type", "industry", "region", "location")
    }
    people_filter_active = any(people_filters.values())
    job_filter_active = any(job_filters.values())
    organization_filter_active = any(organization_filters.values())

    if category == "people" and not term and not people_filter_active:
        raise SearchError("EMPTY_QUERY", "Enter a term or choose a people filter.")
    if category == "jobs" and not term and not job_filter_active:
        raise SearchError("EMPTY_QUERY", "Enter a term or choose a jobs filter.")
    if category == "companies" and not term and not organization_filter_active:
        raise SearchError("EMPTY_QUERY", "Enter a term or choose an organization filter.")

    if category in {"all", "people"} and (term or people_filter_active):
        people_filters["q"] = term
        result["people"] = search_people(
            people_filters,
            viewer=viewer,
            page=page,
            per_page=per_page,
            rate_limit=False,
        )
        result["skills"] = search_skills(term or filters.get("skill"), viewer=viewer)

    if category in {"all", "jobs"} and (term or job_filter_active):
        job_filters["q"] = term
        try:
            result["jobs"] = search_jobs(
                job_filters,
                page=page,
                per_page=per_page,
                user=viewer,
            )
        except JobError as error:
            raise SearchError(error.code, str(error), error.status_code) from error

    if category in {"all", "companies"} and (term or organization_filter_active):
        try:
            result["companies"] = search_public_organizations(
                query=term or None,
                organization_type=organization_filters["organization_type"] or None,
                industry=organization_filters["industry"] or None,
                region_code=organization_filters["region"] or None,
                location=organization_filters["location"] or None,
                page=page,
                per_page=per_page,
            )
        except OrganizationError as error:
            raise SearchError(error.code, str(error), error.status_code) from error

    if term and category in {"all", "posts"}:
        try:
            result["posts"] = search_posts(
                term,
                viewer_id=viewer.id if viewer is not None and viewer.is_authenticated else None,
                page=page,
                per_page=per_page,
            )
        except FeedError as error:
            raise SearchError(error.code, str(error), error.status_code) from error

    return result


def search_suggestions(query, *, viewer=None, limit=4):
    term = " ".join((query or "").split())
    if not term:
        return {"people": [], "jobs": [], "companies": [], "skills": []}
    if len(term) > 120:
        raise SearchError("INVALID_QUERY", "Search terms must be 120 characters or fewer.")
    _consume_search_limit(viewer, "search_suggestions", 120)

    people = search_people(
        {"q": term},
        viewer=viewer,
        page=1,
        per_page=limit,
        rate_limit=False,
    ).items
    try:
        jobs = search_jobs({"q": term}, page=1, per_page=limit, user=viewer).items
    except JobError as error:
        raise SearchError(error.code, str(error), error.status_code) from error
    companies = search_public_organizations(query=term, page=1, per_page=limit).items

    return {
        "people": [
            {
                "id": profile.user.id,
                "title": profile.user.full_name,
                "subtitle": profile.headline if profile.headline else None,
            }
            for profile in people
        ],
        "jobs": [
            {
                "id": job.id,
                "title": job.title,
                "subtitle": job.organization.name,
            }
            for job in jobs
        ],
        "companies": [
            {
                "id": organization.id,
                "slug": organization.slug,
                "title": organization.name,
                "subtitle": organization.industry.name if organization.industry else None,
            }
            for organization in companies
        ],
        "skills": search_skills(term, viewer=viewer, limit=limit),
    }
