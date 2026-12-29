import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Mapping

from flask import has_app_context, url_for
from sqlalchemy import and_, case, exists, func, not_, or_, select
from sqlalchemy.orm import aliased, joinedload

from app.extensions import db
from app.models.identity import User
from app.models.networking import Connection, ConnectionRequest, Following, UserBlock
from app.models.professional import (
    Certification,
    EducationHistory,
    EmploymentHistory,
    ProfessionalInterest,
    ProfessionalProfile,
    ProfileInterest,
    ProfileSkill,
    Project,
    Skill,
)
from app.recommendations.scoring import (
    LocationSignal,
    ProfessionalSignals,
    experience_terms,
    normalize_label,
    normalize_signal_weights,
    score_professional_pair,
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


MAX_SIGNAL_CANDIDATES = 250
MAX_FALLBACK_CANDIDATES = 250
MAX_COLD_START_CANDIDATES = MAX_SIGNAL_CANDIDATES + MAX_FALLBACK_CANDIDATES
MAX_PAGE_SIZE = 50
MAX_PAGE_NUMBER = 1_000_000


class RecommendationError(IntelligenceError):
    def __init__(self, code, message, status_code=400):
        super().__init__(code, message, status_code)


@dataclass(frozen=True)
class RecommendationPage:
    items: list[dict]
    page: int
    per_page: int
    total: int
    pages: int
    has_next: bool
    has_prev: bool
    candidate_pool_limited: bool


def _validate_pagination(page, per_page):
    try:
        return validate_pagination(
            page,
            per_page,
            max_page=MAX_PAGE_NUMBER,
            max_per_page=MAX_PAGE_SIZE,
        )
    except IntelligenceError as error:
        raise RecommendationError(error.code, str(error)) from error


def _profile_query_options():
    return (
        joinedload(ProfessionalProfile.industry),
        joinedload(ProfessionalProfile.region),
        joinedload(ProfessionalProfile.district),
        joinedload(ProfessionalProfile.locality),
    )


def _anchor_profile(viewer_id, reference_profile_id):
    if viewer_id is not None:
        return db.session.scalar(
            select(ProfessionalProfile)
            .where(ProfessionalProfile.user_id == viewer_id)
            .options(*_profile_query_options())
        )
    if reference_profile_id is None:
        return None
    return db.session.scalar(
        select(ProfessionalProfile)
        .join(User, User.id == ProfessionalProfile.user_id)
        .where(
            ProfessionalProfile.id == reference_profile_id,
            ProfessionalProfile.visibility == "public",
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        )
        .options(*_profile_query_options())
    )


def _anchor_signals(profile, viewer_id):
    if profile is None:
        return (
            ProfessionalSignals(
                skills=None,
                interests=frozenset(),
                industry_id=None,
                experience_terms=None,
                location=None,
                profile_completeness=0.0,
            ),
            set(),
            set(),
        )

    is_owner = viewer_id == profile.user_id
    can_use_skills = profile.show_skills or is_owner
    skill_rows = (
        db.session.execute(
            select(ProfileSkill.skill_id, Skill.normalized_name)
            .join(Skill, Skill.id == ProfileSkill.skill_id)
            .where(ProfileSkill.profile_id == profile.id)
        ).all()
        if can_use_skills
        else []
    )
    skill_ids = {row.skill_id for row in skill_rows if normalize_label(row.normalized_name)}
    skills = (
        frozenset(
            normalized
            for row in skill_rows
            if (normalized := normalize_label(row.normalized_name)) is not None
        )
        if can_use_skills
        else None
    )

    interest_rows = db.session.execute(
        select(ProfileInterest.interest_id, ProfessionalInterest.normalized_name)
        .join(ProfileInterest, ProfileInterest.interest_id == ProfessionalInterest.id)
        .where(ProfileInterest.profile_id == profile.id)
    ).all()
    interests = frozenset(
        normalized
        for _, value in interest_rows
        if (normalized := normalize_label(value)) is not None
    )
    interest_ids = {
        interest_id
        for interest_id, value in interest_rows
        if normalize_label(value) is not None
    }

    can_use_experience = profile.show_employment or is_owner
    title_rows = (
        db.session.scalars(
            select(EmploymentHistory.title).where(
                EmploymentHistory.profile_id == profile.id
            )
        ).all()
        if can_use_experience
        else []
    )
    titles = frozenset(
        term
        for title in title_rows
        for term in experience_terms(title)
    )
    location = (
        LocationSignal(
            country_code=profile.country_code,
            region_id=profile.region_id,
            district_id=profile.district_id,
            locality_id=profile.locality_id,
        )
        if profile.show_location
        else None
    )
    return (
        ProfessionalSignals(
            skills=skills,
            interests=interests,
            industry_id=profile.industry_id,
            experience_terms=titles if can_use_experience else None,
            location=location,
            profile_completeness=0.0,
        ),
        skill_ids,
        interest_ids,
    )


def _eligible_query(viewer_id, excluded_user_ids, exclude_followed):
    query = (
        select(ProfessionalProfile.id)
        .join(User, User.id == ProfessionalProfile.user_id)
        .where(
            *eligible_public_profile_conditions(ProfessionalProfile, User),
        )
    )
    excluded_user_ids = set(excluded_user_ids)
    if viewer_id is not None:
        excluded_user_ids.add(viewer_id)
    if excluded_user_ids:
        query = query.where(not_(ProfessionalProfile.user_id.in_(excluded_user_ids)))

    if viewer_id is not None:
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
        query = query.where(not_blocked, not_(connected), not_(pending))
        if exclude_followed:
            followed = exists(
                select(Following.id).where(
                    Following.follower_id == viewer_id,
                    Following.followed_id == ProfessionalProfile.user_id,
                )
            )
            query = query.where(not_(followed))
    return query


def _matching_conditions(anchor, anchor_signals, skill_ids, interest_ids):
    conditions = []
    if skill_ids:
        conditions.append(
            and_(
                ProfessionalProfile.show_skills.is_(True),
                exists(
                    select(ProfileSkill.id).where(
                        ProfileSkill.profile_id == ProfessionalProfile.id,
                        ProfileSkill.skill_id.in_(skill_ids),
                    )
                ),
            )
        )
    if interest_ids:
        conditions.append(
            exists(
                select(ProfileInterest.id).where(
                    ProfileInterest.profile_id == ProfessionalProfile.id,
                    ProfileInterest.interest_id.in_(interest_ids),
                )
            )
        )
    if anchor.industry_id is not None:
        conditions.append(ProfessionalProfile.industry_id == anchor.industry_id)
    if anchor_signals.location is not None:
        if anchor.region_id is not None:
            conditions.append(
                and_(
                    ProfessionalProfile.show_location.is_(True),
                    ProfessionalProfile.region_id == anchor.region_id,
                )
            )
    if anchor_signals.experience_terms:
        role_terms = sorted(anchor_signals.experience_terms)[:16]
        conditions.append(
            and_(
                ProfessionalProfile.show_employment.is_(True),
                exists(
                    select(EmploymentHistory.id).where(
                        EmploymentHistory.profile_id == ProfessionalProfile.id,
                        or_(
                            *[
                                EmploymentHistory.title.ilike(f"%{term}%")
                                for term in role_terms
                            ]
                        ),
                    )
                ),
            )
        )
    return conditions


def _candidate_ids(
    eligible_query,
    anchor,
    anchor_signals,
    skill_ids,
    interest_ids,
):
    match_conditions = (
        _matching_conditions(anchor, anchor_signals, skill_ids, interest_ids)
        if anchor is not None
        else []
    )
    matching_ids = []
    truncated = False
    if match_conditions:
        matching_rows = db.session.scalars(
            eligible_query.where(or_(*match_conditions))
            .order_by(ProfessionalProfile.updated_at.desc(), ProfessionalProfile.id.asc())
            .limit(MAX_SIGNAL_CANDIDATES + 1)
        ).all()
        truncated = len(matching_rows) > MAX_SIGNAL_CANDIDATES
        matching_ids = matching_rows[:MAX_SIGNAL_CANDIDATES]
        fallback_query = eligible_query
        if matching_ids:
            fallback_query = fallback_query.where(
                not_(ProfessionalProfile.id.in_(matching_ids))
            )
        fallback_limit = (
            MAX_FALLBACK_CANDIDATES
            if matching_ids
            else MAX_COLD_START_CANDIDATES
        )
    else:
        fallback_query = eligible_query
        fallback_limit = MAX_COLD_START_CANDIDATES

    fallback_rows = db.session.scalars(
        fallback_query.order_by(
            ProfessionalProfile.updated_at.desc(),
            ProfessionalProfile.id.asc(),
        ).limit(fallback_limit + 1)
    ).all()
    if len(fallback_rows) > fallback_limit:
        truncated = True
        fallback_rows = fallback_rows[:fallback_limit]

    candidate_ids = list(dict.fromkeys(matching_ids + fallback_rows))
    return candidate_ids, truncated


def _visible_candidate_signals(profiles, has_evidence):
    profile_ids = [profile.id for profile, _, *_ in profiles]
    if not profile_ids:
        return {}

    skills_by_profile = {
        profile.id: set()
        for profile, *_ in profiles
        if profile.show_skills
    }
    for profile_id, raw_name in db.session.execute(
        select(ProfileSkill.profile_id, Skill.normalized_name)
        .join(Skill, Skill.id == ProfileSkill.skill_id)
        .join(ProfessionalProfile, ProfessionalProfile.id == ProfileSkill.profile_id)
        .where(
            ProfileSkill.profile_id.in_([profile.id for profile, *_ in profiles]),
            ProfessionalProfile.show_skills.is_(True),
        )
    ).all():
        name = normalize_label(raw_name)
        if name:
            skills_by_profile[profile_id].add(name)

    interests_by_profile = {
        profile.id: set()
        for profile, *_ in profiles
    }
    for profile_id, raw_name in db.session.execute(
        select(ProfileInterest.profile_id, ProfessionalInterest.normalized_name)
        .join(
            ProfessionalInterest,
            ProfessionalInterest.id == ProfileInterest.interest_id,
        )
        .where(
            ProfileInterest.profile_id.in_([profile.id for profile, *_ in profiles])
        )
    ).all():
        name = normalize_label(raw_name)
        if name:
            interests_by_profile[profile_id].add(name)

    experience_by_profile = {
        profile.id: set()
        for profile, *_ in profiles
        if profile.show_employment
    }
    for profile_id, title in db.session.execute(
        select(EmploymentHistory.profile_id, EmploymentHistory.title)
        .join(
            ProfessionalProfile,
            ProfessionalProfile.id == EmploymentHistory.profile_id,
        )
        .where(
            EmploymentHistory.profile_id.in_([profile.id for profile, *_ in profiles]),
            ProfessionalProfile.show_employment.is_(True),
        )
    ).all():
        experience_by_profile[profile_id].update(experience_terms(title))

    results = {}
    for profile, _, *_ in profiles:
        location = (
            LocationSignal(
                country_code=profile.country_code,
                region_id=profile.region_id,
                district_id=profile.district_id,
                locality_id=profile.locality_id,
            )
            if profile.show_location
            else None
        )
        values = [
            bool(profile.headline and profile.headline.strip()),
            bool(profile.about and profile.about.strip()),
            profile.industry_id is not None,
            bool(interests_by_profile[profile.id]),
        ]
        if profile.show_skills:
            values.append(bool(skills_by_profile.get(profile.id)))
        if profile.show_employment:
            values.append(bool(experience_by_profile.get(profile.id)))
        if profile.show_education:
            values.append(bool(has_evidence[profile.id][1]))
        if profile.show_certifications:
            values.append(bool(has_evidence[profile.id][2]))
        if profile.show_projects:
            values.append(bool(has_evidence[profile.id][3]))
        if profile.show_location:
            values.append(bool(location and (location.country_code or location.region_id)))
        completeness = sum(values) / len(values) if values else 0.0
        results[profile.id] = ProfessionalSignals(
            skills=(
                frozenset(skills_by_profile.get(profile.id, set()))
                if profile.show_skills
                else None
            ),
            interests=frozenset(interests_by_profile[profile.id]),
            industry_id=profile.industry_id,
            experience_terms=(
                frozenset(experience_by_profile.get(profile.id, set()))
                if profile.show_employment
                else None
            ),
            location=location,
            profile_completeness=completeness,
        )
    return results


def _mutual_connection_counts(viewer_id, candidate_user_ids):
    if viewer_id is None or not candidate_user_ids:
        return {}

    viewer_connections = (
        select(
            case(
                (Connection.user_low_id == viewer_id, Connection.user_high_id),
                else_=Connection.user_low_id,
            ).label("mutual_user_id")
        )
        .where(
            or_(
                Connection.user_low_id == viewer_id,
                Connection.user_high_id == viewer_id,
            )
        )
        .subquery()
    )
    candidate_endpoint = Connection.user_low_id.in_(candidate_user_ids)
    candidate_edges = (
        select(
            case(
                (candidate_endpoint, Connection.user_low_id),
                else_=Connection.user_high_id,
            ).label("candidate_id"),
            case(
                (candidate_endpoint, Connection.user_high_id),
                else_=Connection.user_low_id,
            ).label("mutual_user_id"),
        )
        .where(
            or_(
                Connection.user_low_id.in_(candidate_user_ids),
                Connection.user_high_id.in_(candidate_user_ids),
            )
        )
        .subquery()
    )
    mutual_profile = aliased(ProfessionalProfile)
    mutual_user = aliased(User)
    not_blocked_by_viewer = not_blocked_condition(
        viewer_id,
        candidate_edges.c.mutual_user_id,
    )
    not_blocked_by_candidate = not_blocked_condition(
        candidate_edges.c.candidate_id,
        candidate_edges.c.mutual_user_id,
    )
    rows = db.session.execute(
        select(
            candidate_edges.c.candidate_id,
            func.count(func.distinct(candidate_edges.c.mutual_user_id)),
        )
        .join(
            viewer_connections,
            viewer_connections.c.mutual_user_id
            == candidate_edges.c.mutual_user_id,
        )
        .join(
            mutual_profile,
            mutual_profile.user_id == candidate_edges.c.mutual_user_id,
        )
        .join(mutual_user, mutual_user.id == mutual_profile.user_id)
        .where(
            mutual_profile.visibility == "public",
            *eligible_public_profile_conditions(mutual_profile, mutual_user),
            not_blocked_by_viewer,
            not_blocked_by_candidate,
        )
        .group_by(candidate_edges.c.candidate_id)
    ).all()
    return {candidate_id: count for candidate_id, count in rows}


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
    if profile.country_code == "GH":
        return "Ghana"
    return profile.country_code or None


def _serialize_recommendation(profile, user, score):
    image_url = None
    if profile.profile_photo_key:
        image_url = url_for(
            "profiles.profile_media",
            user_id=profile.user_id,
            slot="profile",
            filename=profile.profile_photo_key.rsplit("/", 1)[-1],
        )
    return {
        "id": user.id,
        "full_name": user.full_name,
        "headline": profile.headline,
        "location": _public_location(profile),
        "profile_url": url_for("profiles.public_profile", user_id=user.id),
        "profile_photo_url": image_url,
        "explanation": score.explanation,
    }


def _timestamp_key(value):
    if value is None:
        return 0.0
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


@instrument_engine("professional_discovery")
def recommend_professionals(
    viewer_id,
    *,
    page=1,
    per_page=20,
    reference_profile_id=None,
    excluded_user_ids: Iterable[int] = (),
    exclude_followed=True,
    weights=None,
):
    require_engine_enabled("professional_discovery")
    page, per_page = _validate_pagination(page, per_page)
    if weights is None and has_app_context():
        weights = get_engine_weights("professional_discovery")
    if weights is not None and not isinstance(weights, Mapping):
        raise RecommendationError("INVALID_WEIGHTS", "Recommendation weights must be a mapping.")
    try:
        weights = normalize_signal_weights(weights)
    except ValueError as error:
        raise RecommendationError("INVALID_WEIGHTS", str(error)) from error

    anchor = _anchor_profile(viewer_id, reference_profile_id)
    if anchor is None and reference_profile_id is not None and viewer_id is None:
        return RecommendationPage(
            items=[],
            page=page,
            per_page=per_page,
            total=0,
            pages=0,
            has_next=False,
            has_prev=False,
            candidate_pool_limited=False,
        )
    anchor_signals, skill_ids, interest_ids = _anchor_signals(anchor, viewer_id)
    excluded_user_ids = set(excluded_user_ids or ())
    if anchor is not None:
        excluded_user_ids.add(anchor.user_id)
    eligible_query = _eligible_query(
        viewer_id,
        excluded_user_ids,
        exclude_followed,
    )
    candidate_ids, candidate_pool_limited = _candidate_ids(
        eligible_query,
        anchor,
        anchor_signals,
        skill_ids,
        interest_ids,
    )
    if not candidate_ids:
        return RecommendationPage(
            items=[],
            page=page,
            per_page=per_page,
            total=0,
            pages=0,
            has_next=False,
            has_prev=False,
            candidate_pool_limited=candidate_pool_limited,
        )

    has_employment = exists(
        select(EmploymentHistory.id).where(
            EmploymentHistory.profile_id == ProfessionalProfile.id
        )
    )
    has_education = exists(
        select(EducationHistory.id).where(
            EducationHistory.profile_id == ProfessionalProfile.id
        )
    )
    has_certification = exists(
        select(Certification.id).where(
            Certification.profile_id == ProfessionalProfile.id
        )
    )
    has_project = exists(
        select(Project.id).where(Project.profile_id == ProfessionalProfile.id)
    )
    candidate_rows = db.session.execute(
        select(
            ProfessionalProfile,
            User,
            case(
                (ProfessionalProfile.show_employment.is_(True), has_employment),
                else_=False,
            ),
            case(
                (ProfessionalProfile.show_education.is_(True), has_education),
                else_=False,
            ),
            case(
                (
                    ProfessionalProfile.show_certifications.is_(True),
                    has_certification,
                ),
                else_=False,
            ),
            case(
                (ProfessionalProfile.show_projects.is_(True), has_project),
                else_=False,
            ),
        )
        .join(User, User.id == ProfessionalProfile.user_id)
        .where(ProfessionalProfile.id.in_(candidate_ids))
        .options(*_profile_query_options())
    ).all()
    profile_rows = [(profile, user) for profile, user, *_ in candidate_rows]
    has_evidence = {
        profile.id: list(row[2:])
        for row in candidate_rows
        for profile in (row[0],)
    }
    candidate_signals = _visible_candidate_signals(profile_rows, has_evidence)
    mutual_counts = _mutual_connection_counts(
        viewer_id,
        [user.id for _, user in profile_rows],
    )

    scored = []
    seen_user_ids = set()
    for profile, user in profile_rows:
        if user.id in seen_user_ids:
            continue
        seen_user_ids.add(user.id)
        score = score_professional_pair(
            anchor_signals,
            candidate_signals[profile.id],
            mutual_connection_count=(
                mutual_counts.get(user.id, 0) if viewer_id is not None else None
            ),
            weights=weights,
        )
        scored.append((profile, user, score))
    scored = deterministic_rank(
        scored,
        score=lambda item: item[2].score,
        tie_breakers=(
            lambda item: -_timestamp_key(item[0].updated_at),
            lambda item: item[1].id,
        ),
    )

    total = len(scored)
    pages = math.ceil(total / per_page) if total else 0
    start = (page - 1) * per_page
    items = [
        _serialize_recommendation(profile, user, score)
        for profile, user, score in scored[start : start + per_page]
    ]
    return RecommendationPage(
        items=items,
        page=page,
        per_page=per_page,
        total=total,
        pages=pages,
        has_next=page < pages,
        has_prev=page > 1 and start < total,
        candidate_pool_limited=candidate_pool_limited,
    )
