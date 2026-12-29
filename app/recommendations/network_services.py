import math
from dataclasses import dataclass
from datetime import timezone

from flask import has_app_context, has_request_context, url_for
from sqlalchemy import and_, case, exists, not_, or_, select
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models.identity import User
from app.models.networking import Connection, ConnectionRequest, Following
from app.models.organizations import Organization, OrganizationMembership
from app.models.professional import (
    EmploymentHistory,
    ProfessionalInterest,
    ProfessionalProfile,
    ProfileInterest,
    ProfileSkill,
    Skill,
)
from app.recommendations.network_scoring import (
    NetworkCandidateSignals,
    NetworkViewerSignals,
    experience_terms,
    normalize_network_name,
    normalize_network_weights,
    score_network_candidate,
)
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
MAX_CANDIDATE_POOL = 250


class NetworkRecommendationError(IntelligenceError):
    def __init__(self, code, message, status_code=400):
        super().__init__(code, message, status_code)


@dataclass(frozen=True)
class NetworkRecommendationPage:
    items: list[dict]
    page: int
    per_page: int
    total: int
    pages: int
    has_next: bool
    has_prev: bool
    categories: dict


def _pagination(page, per_page):
    try:
        return validate_pagination(
            page,
            per_page,
            max_page=MAX_PAGE_NUMBER,
            max_per_page=MAX_PAGE_SIZE,
        )
    except IntelligenceError as error:
        raise NetworkRecommendationError(error.code, str(error)) from error


def _network_weights(weights):
    if weights is not None:
        try:
            return normalize_network_weights(weights)
        except ValueError as error:
            raise NetworkRecommendationError("INVALID_WEIGHTS", str(error)) from error
    if has_app_context():
        weights = get_engine_weights("networking")
    try:
        return normalize_network_weights(weights)
    except ValueError as error:
        raise NetworkRecommendationError("INVALID_WEIGHTS", str(error)) from error


def _viewer_profile(viewer_id):
    return db.session.scalar(
        select(ProfessionalProfile)
        .where(ProfessionalProfile.user_id == viewer_id)
        .options(
            selectinload(ProfessionalProfile.region),
            selectinload(ProfessionalProfile.district),
            selectinload(ProfessionalProfile.locality),
            selectinload(ProfessionalProfile.skills).selectinload(ProfileSkill.skill),
            selectinload(ProfessionalProfile.interests).selectinload(ProfileInterest.interest),
            selectinload(ProfessionalProfile.employment_history),
        )
    )


def _public_membership_ids(viewer_id=None, profile_ids=None):
    conditions = [
        OrganizationMembership.active.is_(True),
        Organization.visibility == "public",
    ]
    if viewer_id is not None:
        conditions.append(OrganizationMembership.user_id == viewer_id)
    if profile_ids:
        conditions.append(
            OrganizationMembership.user_id.in_(profile_ids)
        )
    rows = db.session.execute(
        select(
            OrganizationMembership.user_id,
            OrganizationMembership.organization_id,
        )
        .join(
            Organization,
            Organization.id == OrganizationMembership.organization_id,
        )
        .where(*conditions)
    ).all()
    result = {}
    for user_id, organization_id in rows:
        result.setdefault(user_id, set()).add(organization_id)
    return result


def _profile_signals(profile, membership_ids=None):
    if profile is None:
        return NetworkViewerSignals(
            skill_names=None,
            interest_names=frozenset(),
            industry_id=None,
            experience_terms=None,
            organization_ids=frozenset(),
            country_code=None,
            region_id=None,
            district_id=None,
            locality_id=None,
        )
    skill_names = None
    if profile.show_skills:
        skill_names = frozenset(
            normalized
            for raw_name in (
                item.skill.normalized_name for item in profile.skills
            )
            if (normalized := normalize_network_name(raw_name)) is not None
        )
    interest_names = frozenset(
        normalized
        for raw_name in (
            item.interest.normalized_name for item in profile.interests
        )
        if (normalized := normalize_network_name(raw_name)) is not None
    )
    title_terms = frozenset(
        term
        for item in profile.employment_history
        for term in experience_terms(item.title)
    ) if profile.show_employment else None
    location = (
        (
            profile.country_code,
            profile.region_id,
            profile.district_id,
            profile.locality_id,
        )
        if profile.show_location
        else (None, None, None, None)
    )
    return NetworkViewerSignals(
        skill_names=skill_names,
        interest_names=interest_names,
        industry_id=profile.industry_id,
        experience_terms=title_terms,
        organization_ids=frozenset(membership_ids or set()),
        country_code=location[0],
        region_id=location[1],
        district_id=location[2],
        locality_id=location[3],
    )


def _candidate_signals(profile, membership_ids=None):
    base = _profile_signals(profile, membership_ids)
    return NetworkCandidateSignals(
        skill_names=base.skill_names,
        interest_names=base.interest_names,
        industry_id=base.industry_id,
        experience_terms=base.experience_terms,
        organization_ids=base.organization_ids,
        country_code=base.country_code,
        region_id=base.region_id,
        district_id=base.district_id,
        locality_id=base.locality_id,
    )


def _eligible_query(viewer_id):
    query = (
        select(ProfessionalProfile)
        .join(User, User.id == ProfessionalProfile.user_id)
        .where(
            *eligible_public_profile_conditions(ProfessionalProfile, User),
            ProfessionalProfile.user_id != viewer_id,
        )
    )
    not_blocked = not_blocked_condition(
        viewer_id,
        ProfessionalProfile.user_id,
    )
    connected = exists(
        select(Connection.id).where(
            or_(
                and_(
                    Connection.user_low_id == viewer_id,
                    Connection.user_high_id == ProfessionalProfile.user_id,
                ),
                and_(
                    Connection.user_high_id == viewer_id,
                    Connection.user_low_id == ProfessionalProfile.user_id,
                ),
            )
        )
    )
    pending = exists(
        select(ConnectionRequest.id).where(
            ConnectionRequest.status == "pending",
            or_(
                and_(
                    ConnectionRequest.requester_id == viewer_id,
                    ConnectionRequest.recipient_id == ProfessionalProfile.user_id,
                ),
                and_(
                    ConnectionRequest.recipient_id == viewer_id,
                    ConnectionRequest.requester_id == ProfessionalProfile.user_id,
                ),
            ),
        )
    )
    return query.where(not_blocked, not_(connected), not_(pending))


def _connection_neighbors(viewer_id, candidate_ids=None):
    viewer_rows = db.session.execute(
        select(
            case(
                (Connection.user_low_id == viewer_id, Connection.user_high_id),
                else_=Connection.user_low_id,
            )
        ).where(
            or_(
                Connection.user_low_id == viewer_id,
                Connection.user_high_id == viewer_id,
            )
        )
    ).scalars().all()
    viewer_neighbors = set(viewer_rows)

    candidate_neighbors = {}
    if candidate_ids:
        rows = db.session.execute(
            select(
                Connection.user_low_id,
                Connection.user_high_id,
            ).where(
                or_(
                    Connection.user_low_id.in_(candidate_ids),
                    Connection.user_high_id.in_(candidate_ids),
                )
            )
        ).all()
        candidate_id_set = set(candidate_ids)
        for low_id, high_id in rows:
            if low_id in candidate_id_set:
                candidate_neighbors.setdefault(low_id, set()).add(high_id)
            if high_id in candidate_id_set:
                candidate_neighbors.setdefault(high_id, set()).add(low_id)
    return viewer_neighbors, candidate_neighbors


def _mutual_and_second_degree(viewer_id, candidate_ids):
    viewer_neighbors, candidate_neighbors = _connection_neighbors(
        viewer_id,
        candidate_ids,
    )
    mutual = {}
    second_degree = {}
    for candidate_id in candidate_ids:
        candidate_neighbor_ids = candidate_neighbors.get(candidate_id, set())
        mutual_ids = viewer_neighbors & candidate_neighbor_ids
        extended_ids = candidate_neighbor_ids - viewer_neighbors - {viewer_id}
        mutual[candidate_id] = len(mutual_ids)
        second_degree[candidate_id] = len(extended_ids)
    return mutual, second_degree


def _follow_relevance(viewer_id, viewer_neighbors, candidate_ids):
    if not candidate_ids:
        return {}
    relevant_ids = set(viewer_neighbors)
    relevant_ids.update(
        db.session.scalars(
            select(Following.followed_id).where(
                Following.follower_id == viewer_id
            )
        ).all()
    )
    if not relevant_ids:
        return {candidate_id: 0 for candidate_id in candidate_ids}
    rows = db.session.execute(
        select(Following.followed_id, Following.follower_id)
        .where(
            Following.followed_id.in_(candidate_ids),
            Following.follower_id.in_(relevant_ids),
        )
    ).all()
    counts = {candidate_id: 0 for candidate_id in candidate_ids}
    for candidate_id, follower_id in rows:
        counts[candidate_id] += 1
    return counts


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


def _serialize(profile, score):
    photo_url = None
    if profile.profile_photo_key:
        photo_url = (
            url_for(
                "profiles.profile_media",
                user_id=profile.user_id,
                slot="profile",
                filename=profile.profile_photo_key.rsplit("/", 1)[-1],
            )
            if has_request_context()
            else f"/profiles/{profile.user_id}/media/profile"
        )
    primary_category = score.categories[0] if score.categories else "People You May Know"
    return {
        "id": profile.user_id,
        "full_name": profile.user.full_name,
        "headline": profile.headline,
        "location": _public_location(profile),
        "profile_url": (
            url_for("profiles.public_profile", user_id=profile.user_id)
            if has_request_context()
            else f"/professionals/{profile.user_id}"
        ),
        "profile_photo_url": photo_url,
        "explanation": score.explanation,
        "category": primary_category,
        "categories": list(score.categories),
    }


@instrument_engine("networking")
def recommend_network(viewer_id, page=1, per_page=20, weights=None):
    require_engine_enabled("networking")
    page, per_page = _pagination(page, per_page)
    weights = _network_weights(weights)
    viewer_profile = _viewer_profile(viewer_id)
    viewer_orgs = _public_membership_ids(viewer_id=viewer_id)
    viewer_signals = _profile_signals(
        viewer_profile,
        membership_ids=viewer_orgs.get(viewer_id, set()),
    )

    eligible_profiles = db.session.scalars(
        _eligible_query(viewer_id)
        .options(
            selectinload(ProfessionalProfile.user),
            selectinload(ProfessionalProfile.region),
            selectinload(ProfessionalProfile.district),
            selectinload(ProfessionalProfile.locality),
            selectinload(ProfessionalProfile.skills).selectinload(ProfileSkill.skill),
            selectinload(ProfessionalProfile.interests).selectinload(ProfileInterest.interest),
            selectinload(ProfessionalProfile.employment_history),
        )
        .order_by(ProfessionalProfile.updated_at.desc(), ProfessionalProfile.id.asc())
        .limit(MAX_CANDIDATE_POOL)
    ).all()
    if not eligible_profiles:
        return NetworkRecommendationPage(
            items=[], page=page, per_page=per_page, total=0, pages=0,
            has_next=False, has_prev=False, categories={},
        )

    candidate_ids = [profile.user_id for profile in eligible_profiles]
    candidate_orgs = _public_membership_ids(profile_ids=candidate_ids)
    mutual_counts, second_degree_counts = _mutual_and_second_degree(
        viewer_id,
        candidate_ids,
    )
    viewer_neighbors, _ = _connection_neighbors(viewer_id)
    follow_counts = _follow_relevance(
        viewer_id,
        viewer_neighbors,
        candidate_ids,
    )

    scored = []
    seen = set()
    for profile in eligible_profiles:
        if profile.user_id in seen:
            continue
        seen.add(profile.user_id)
        candidate_signals = _candidate_signals(
            profile,
            membership_ids=candidate_orgs.get(profile.user_id, set()),
        )
        result = score_network_candidate(
            viewer_signals,
            candidate_signals,
            mutual_connection_count=mutual_counts.get(profile.user_id, 0),
            second_degree_count=second_degree_counts.get(profile.user_id, 0),
            follow_relevance_count=follow_counts.get(profile.user_id, 0),
            weights=weights,
        )
        scored.append((profile, result))
    def _updated_at_key(profile):
        value = profile.updated_at
        if value is None:
            return 0.0
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.timestamp()

    scored = deterministic_rank(
        scored,
        score=lambda pair: pair[1].score,
        tie_breakers=(
            lambda pair: -_updated_at_key(pair[0]),
            lambda pair: pair[0].user_id,
        ),
    )

    total = len(scored)
    pages = math.ceil(total / per_page) if total else 0
    start = (page - 1) * per_page
    items = [
        _serialize(profile, score)
        for profile, score in scored[start:start + per_page]
    ]

    category_names = [
        "People You May Know",
        "Professionals in Your Extended Network",
        "Professionals in Your Industry",
        "Shared Organization Connections",
        "Professionals With Similar Interests",
        "Similar Professionals",
    ]
    categories = {}
    for category in category_names:
        category_items = [
            _serialize(profile, score)
            for profile, score in scored
            if category in score.categories
        ]
        if category_items:
            categories[category] = category_items[:50]
    return NetworkRecommendationPage(
        items=items,
        page=page,
        per_page=per_page,
        total=total,
        pages=pages,
        has_next=page < pages,
        has_prev=page > 1 and start < total,
        categories=categories,
    )
