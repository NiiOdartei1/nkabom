from sqlalchemy import and_, exists, not_, or_, select

from app.extensions import db
from app.models.identity import User
from app.models.professional import (
    District,
    GhanaRegion,
    Industry,
    Locality,
    ProfileSkill,
    ProfessionalProfile,
    Skill,
)
from app.models.networking import UserBlock
from app.services.activity_service import RateLimitExceeded, consume_rate_limit


class SearchError(ValueError):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _search_subject(viewer):
    if viewer is not None and viewer.is_authenticated:
        return viewer
    return None


def search_people(filters, viewer=None, page=1, per_page=20):
    if not isinstance(filters, dict):
        raise SearchError("INVALID_FILTERS", "Search filters must be an object.")
    try:
        consume_rate_limit(
            _search_subject(viewer),
            "people_search",
            60,
            60,
        )
    except RateLimitExceeded as error:
        raise SearchError("RATE_LIMITED", str(error), 429) from error

    for key, value in filters.items():
        if value is not None and (not isinstance(value, str) or len(value) > 120):
            raise SearchError("INVALID_FILTER", f"{key} must be text of 120 characters or fewer.")

    query = (
        select(ProfessionalProfile)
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

    term = (filters.get("q") or "").strip()
    if term:
        pattern = f"%{term}%"
        query = query.where(or_(User.full_name.ilike(pattern), ProfessionalProfile.headline.ilike(pattern)))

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
                Skill.name.ilike(f"%{skill}%"),
            )
        )
        query = query.where(has_skill)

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
        pattern = f"%{location}%"
        query = query.where(
            or_(
                ProfessionalProfile.country_code.ilike(pattern),
                ProfessionalProfile.region.has(GhanaRegion.name.ilike(pattern)),
                ProfessionalProfile.district.has(District.name.ilike(pattern)),
                ProfessionalProfile.locality.has(Locality.name.ilike(pattern)),
            )
        )

    page = max(1, min(int(page), 1000000))
    per_page = max(1, min(int(per_page), 50))
    return db.paginate(
        query.order_by(User.full_name.asc(), User.id.asc()),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )
