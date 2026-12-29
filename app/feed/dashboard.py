from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models.communication import UserDashboardPreference
from app.models.networking import Following
from app.models.organizations import Organization
from app.models.professional import ProfessionalProfile
from app.recommendations.career_services import recommend_jobs_for_user
from app.recommendations.core import EngineDisabledError, IntelligenceError
from app.recommendations.network_services import recommend_network
from app.recommendations.services import recommend_professionals


PREFERENCE_FIELDS = (
    "show_professionals",
    "show_jobs",
    "show_development",
    "show_networking",
)


def dashboard_preferences(user_id):
    stored = db.session.get(UserDashboardPreference, user_id)
    if stored is None:
        return {field: True for field in PREFERENCE_FIELDS}
    return {field: getattr(stored, field) for field in PREFERENCE_FIELDS}


def save_dashboard_preferences(user_id, preferences):
    if not isinstance(preferences, dict) or set(preferences) != set(PREFERENCE_FIELDS):
        raise ValueError("All dashboard preferences are required.")
    if any(type(value) is not bool for value in preferences.values()):
        raise ValueError("Dashboard preferences must be boolean values.")

    stored = db.session.get(UserDashboardPreference, user_id)
    if stored is None:
        stored = UserDashboardPreference(user_id=user_id)
        db.session.add(stored)
    for field, value in preferences.items():
        setattr(stored, field, value)
    db.session.commit()
    return dashboard_preferences(user_id)


def _recommendation_section(engine_name, fetch):
    try:
        return {"items": fetch(), "status": "ready"}
    except EngineDisabledError:
        return {"items": [], "status": "disabled"}
    except (IntelligenceError, SQLAlchemyError) as error:
        if isinstance(error, SQLAlchemyError):
            db.session.rollback()
        from flask import current_app

        current_app.logger.warning(
            "Dashboard recommendation unavailable engine=%s error_type=%s",
            engine_name,
            type(error).__name__,
        )
        return {"items": [], "status": "unavailable"}


def _profile_context(user):
    profile = db.session.scalar(
        select(ProfessionalProfile)
        .where(ProfessionalProfile.user_id == user.id)
        .options(
            selectinload(ProfessionalProfile.user),
            selectinload(ProfessionalProfile.skills),
            selectinload(ProfessionalProfile.employment_history),
            selectinload(ProfessionalProfile.education_history),
            selectinload(ProfessionalProfile.certifications),
            selectinload(ProfessionalProfile.projects),
        )
    )
    if profile is None:
        return (
            None,
            [
                {
                    "label": "Add professional profile details",
                    "url_endpoint": "profiles.edit_profile",
                },
                {"label": "Add skills", "url_endpoint": "profiles.manage_skills"},
                {"label": "Add work experience", "url_endpoint": "profiles.manage_employment"},
                {"label": "Add education", "url_endpoint": "profiles.manage_education"},
            ],
            {"percentage": 0, "missing": [], "complete": False},
        )

    from app.profiles.services import profile_completion

    suggestions = []
    if not profile.headline:
        suggestions.append(
            {"label": "Add a professional headline", "url_endpoint": "profiles.edit_profile"}
        )
    if not profile.about:
        suggestions.append(
            {"label": "Write your professional summary", "url_endpoint": "profiles.edit_profile"}
        )
    if not profile.skills:
        suggestions.append({"label": "Add skills", "url_endpoint": "profiles.manage_skills"})
    if not profile.employment_history:
        suggestions.append(
            {"label": "Add work experience", "url_endpoint": "profiles.manage_employment"}
        )
    if not profile.education_history:
        suggestions.append(
            {"label": "Add education", "url_endpoint": "profiles.manage_education"}
        )
    if not profile.profile_photo_key:
        suggestions.append(
            {"label": "Add a profile photo", "url_endpoint": "profiles.edit_profile"}
        )
    return profile, suggestions, profile_completion(profile)


def dashboard_data(user):
    preferences = dashboard_preferences(user.id)
    profile, development_suggestions, completion = _profile_context(user)

    professionals = {"items": [], "status": "hidden"}
    if preferences["show_professionals"]:
        professionals = _recommendation_section(
            "professional_discovery",
            lambda: recommend_professionals(user.id, per_page=4).items,
        )

    networking = {"items": [], "status": "hidden"}
    if preferences["show_networking"]:
        networking = _recommendation_section(
            "networking",
            lambda: recommend_network(user.id, per_page=8).items,
        )
        if networking["items"]:
            recommended_ids = [item["id"] for item in networking["items"]]
            try:
                followed_ids = set(
                    db.session.scalars(
                        select(Following.followed_id).where(
                            Following.follower_id == user.id,
                            Following.followed_id.in_(recommended_ids),
                        )
                    ).all()
                )
            except SQLAlchemyError as error:
                db.session.rollback()
                from flask import current_app

                current_app.logger.warning(
                    "Dashboard follow state unavailable error_type=%s",
                    type(error).__name__,
                )
                networking = {"items": [], "status": "unavailable"}
            else:
                networking["items"] = [
                    item for item in networking["items"] if item["id"] not in followed_ids
                ][:4]

    jobs = {"items": [], "status": "hidden"}
    if preferences["show_jobs"]:
        jobs = _recommendation_section(
            "career_matching",
            lambda: recommend_jobs_for_user(user, per_page=4).items,
        )

    discover_organizations = db.session.scalars(
        select(Organization)
        .where(Organization.visibility == "public")
        .options(
            selectinload(Organization.industry),
            selectinload(Organization.region),
        )
        .order_by(Organization.updated_at.desc(), Organization.name.asc())
        .limit(3)
    ).all()

    return {
        "preferences": preferences,
        "profile": profile,
        "completion": completion,
        "development_suggestions": (
            development_suggestions if preferences["show_development"] else []
        ),
        "professionals": professionals,
        "networking": networking,
        "jobs": jobs,
        "discover_organizations": discover_organizations,
    }
