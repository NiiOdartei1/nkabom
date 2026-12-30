import re
from datetime import date
from urllib.parse import urlsplit

from flask import current_app, url_for
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models.identity import User
from app.models.professional import (
    Certification,
    District,
    EducationHistory,
    EmploymentHistory,
    EmploymentPreference,
    GhanaRegion,
    Industry,
    Language,
    Locality,
    OpenToWorkItem,
    OpenToWorkPreference,
    ProfileInterest,
    ProfileLanguage,
    ProfileSkill,
    ProfessionalInterest,
    ProfessionalProfile,
    Project,
    Skill,
)
from app.services.media_service import (
    MediaValidationError,
    delete_profile_image,
    store_profile_image,
)


SKILL_LEVELS = {"beginner", "intermediate", "advanced", "expert"}
LANGUAGE_LEVELS = {"basic", "conversational", "professional", "fluent", "native"}
EMPLOYMENT_TYPES = {
    "full_time",
    "part_time",
    "contract",
    "temporary",
    "internship",
    "apprenticeship",
    "graduate_trainee",
    "freelance",
    "remote",
}
AVAILABILITY_OPTIONS = {
    "open_to_opportunities",
    "available_now",
    "available_with_notice",
    "not_available",
}
OPEN_TO_WORK_START_DATES = {"immediately", "flexible"}
OPEN_TO_WORK_VISIBILITIES = {"all_members", "recruiters_only", "private"}
OPEN_TO_WORK_WORKPLACES = {"on_site", "hybrid", "remote"}
OPEN_TO_WORK_EMPLOYMENT_TYPES = {
    "full_time",
    "part_time",
    "contract",
    "temporary",
    "internship",
}
RECORD_MODELS = {
    "employment": EmploymentHistory,
    "education": EducationHistory,
    "certifications": Certification,
    "projects": Project,
    "languages": ProfileLanguage,
}


class ProfileError(ValueError):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _open_to_work_values(payload, field, limit, *, required=False):
    values = payload.get(field)
    if not isinstance(values, list):
        raise ProfileError("INVALID_OPEN_TO_WORK", f"{field.replace('_', ' ').title()} must be a list.")
    if len(values) > 10:
        raise ProfileError("INVALID_OPEN_TO_WORK", f"Choose no more than 10 {field.replace('_', ' ')}.")
    cleaned = []
    seen = set()
    for value in values:
        item = _clean_text(value, field.replace("_", " ").title(), limit, required=True)
        normalized = item.casefold()
        if normalized not in seen:
            cleaned.append(item)
            seen.add(normalized)
    if required and not cleaned:
        raise ProfileError("INVALID_OPEN_TO_WORK", f"Choose at least one {field.replace('_', ' ')}.")
    return cleaned


def serialize_open_to_work(preference):
    if preference is None:
        return None
    result = {
        "job_titles": [],
        "locations": [],
        "workplace_preferences": [],
        "employment_types": [],
        "start_date": preference.start_date,
        "visibility": preference.visibility,
    }
    keys = {
        "job_title": "job_titles",
        "location": "locations",
        "workplace": "workplace_preferences",
        "employment_type": "employment_types",
    }
    for item in preference.items:
        result[keys[item.kind]].append(item.value)
    return result


def get_open_to_work(user):
    profile = db.session.scalar(
        select(ProfessionalProfile)
        .where(ProfessionalProfile.user_id == user.id)
        .options(
            selectinload(ProfessionalProfile.open_to_work_preference).selectinload(
                OpenToWorkPreference.items
            )
        )
    )
    return (
        profile.open_to_work_preference
        if profile is not None
        else None
    )


def update_open_to_work(user, payload):
    if not isinstance(payload, dict):
        raise ProfileError("INVALID_OPEN_TO_WORK", "Open to Work preferences must be an object.")
    expected_keys = {
        "job_titles",
        "locations",
        "workplace_preferences",
        "employment_types",
        "start_date",
        "visibility",
    }
    if set(payload) != expected_keys:
        raise ProfileError("INVALID_OPEN_TO_WORK", "Provide all Open to Work preference fields.")

    job_titles = _open_to_work_values(payload, "job_titles", 100, required=True)
    locations = _open_to_work_values(payload, "locations", 120)
    workplaces = _open_to_work_values(
        payload,
        "workplace_preferences",
        16,
        required=True,
    )
    employment_types = _open_to_work_values(
        payload,
        "employment_types",
        24,
        required=True,
    )
    invalid_workplaces = set(workplaces) - OPEN_TO_WORK_WORKPLACES
    invalid_employment_types = set(employment_types) - OPEN_TO_WORK_EMPLOYMENT_TYPES
    start_date = payload.get("start_date")
    visibility = payload.get("visibility")
    if invalid_workplaces:
        raise ProfileError("INVALID_OPEN_TO_WORK", "Choose supported workplace preferences.")
    if invalid_employment_types:
        raise ProfileError("INVALID_OPEN_TO_WORK", "Choose supported employment types.")
    if not isinstance(start_date, str) or start_date not in OPEN_TO_WORK_START_DATES:
        raise ProfileError("INVALID_OPEN_TO_WORK", "Choose a supported start date.")
    if not isinstance(visibility, str) or visibility not in OPEN_TO_WORK_VISIBILITIES:
        raise ProfileError("INVALID_OPEN_TO_WORK", "Choose a supported visibility setting.")

    profile = get_or_create_profile(user, commit=False)
    preference = profile.open_to_work_preference
    if preference is None:
        preference = OpenToWorkPreference(profile=profile)
    preference.start_date = start_date
    preference.visibility = visibility
    db.session.add(preference)
    preference.items.clear()
    db.session.flush()
    for kind, values in (
        ("job_title", job_titles),
        ("location", locations),
        ("workplace", workplaces),
        ("employment_type", employment_types),
    ):
        preference.items.extend(
            OpenToWorkItem(
                kind=kind,
                value=value,
                normalized_value=value.casefold(),
            )
            for value in values
        )
    try:
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise ProfileError(
            "OPEN_TO_WORK_CONFLICT",
            "These Open to Work preferences could not be saved.",
            409,
        ) from error
    return preference


def remove_open_to_work(user):
    preference = get_open_to_work(user)
    if preference is None:
        return False
    db.session.delete(preference)
    db.session.commit()
    return True


def _clean_text(value, field, max_length, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ProfileError("INVALID_FIELD", f"{field} must be text.")
    value = value.strip()
    if required and not value:
        raise ProfileError("REQUIRED_FIELD", f"{field} is required.")
    if len(value) > max_length:
        raise ProfileError("FIELD_TOO_LONG", f"{field} must be {max_length} characters or fewer.")
    return value or None


def _normalized(value):
    return value.casefold()


def _get_or_create_named(model, name):
    normalized_name = _normalized(name)
    instance = db.session.scalar(
        select(model).where(model.normalized_name == normalized_name)
    )
    if instance is not None:
        return instance

    try:
        with db.session.begin_nested():
            instance = model(name=name, normalized_name=normalized_name)
            db.session.add(instance)
            db.session.flush()
    except IntegrityError:
        instance = db.session.scalar(
            select(model).where(model.normalized_name == normalized_name)
        )
        if instance is None:
            raise
    return instance


def get_or_create_profile(user, commit=True):
    profile = db.session.scalar(
        select(ProfessionalProfile).where(ProfessionalProfile.user_id == user.id)
    )
    if profile is None:
        profile = ProfessionalProfile(user_id=user.id)
        db.session.add(profile)
        if commit:
            db.session.commit()
        else:
            db.session.flush()
    return profile


def get_owner_profile(user):
    return get_or_create_profile(user)


def get_public_profile(user_id):
    profile = db.session.scalar(
        select(ProfessionalProfile)
        .join(User, ProfessionalProfile.user_id == User.id)
        .where(
            ProfessionalProfile.user_id == user_id,
            ProfessionalProfile.visibility == "public",
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        )
    )
    return profile


def list_regions():
    return db.session.scalars(select(GhanaRegion).order_by(GhanaRegion.name)).all()


def list_districts(region_code):
    if not region_code:
        return []
    return db.session.scalars(
        select(District)
        .join(GhanaRegion)
        .where(GhanaRegion.code == region_code.upper())
        .order_by(District.name)
    ).all()


def list_localities(district_id):
    if not district_id:
        return []
    return db.session.scalars(
        select(Locality)
        .where(Locality.district_id == district_id)
        .order_by(Locality.name)
    ).all()


def _location_from_payload(profile, payload):
    location_keys = {"country_code", "region_code", "district_name", "locality_name"}
    if not location_keys.intersection(payload):
        return

    country_code = _clean_text(
        payload.get("country_code", profile.country_code),
        "Country code",
        2,
        required=True,
    ).upper()
    if not re.fullmatch(r"[A-Z]{2}", country_code):
        raise ProfileError("INVALID_COUNTRY", "Country code must contain two letters.")

    current_region = profile.region.code if profile.region else ""
    current_district = profile.district.name if profile.district else ""
    current_locality = profile.locality.name if profile.locality else ""
    region_code = _clean_text(payload.get("region_code", current_region), "Region", 8)
    district_name = _clean_text(
        payload.get("district_name", current_district),
        "District",
        120,
    )
    locality_name = _clean_text(
        payload.get("locality_name", current_locality),
        "Locality",
        120,
    )

    region = None
    district = None
    locality = None
    if region_code:
        if country_code != "GH":
            raise ProfileError("INVALID_LOCATION", "Ghana regions require country code GH.")
        region = db.session.scalar(
            select(GhanaRegion).where(GhanaRegion.code == region_code.upper())
        )
        if region is None:
            raise ProfileError("INVALID_REGION", "Select a supported Ghana region.")
    elif district_name or locality_name:
        raise ProfileError("INVALID_LOCATION", "Select a region before entering a district.")

    if district_name:
        district = db.session.scalar(
            select(District).where(
                District.region_id == region.id,
                District.normalized_name == _normalized(district_name),
            )
        )
        if district is None:
            district = District(
                region_id=region.id,
                name=district_name,
                normalized_name=_normalized(district_name),
            )
            db.session.add(district)
            db.session.flush()
    elif locality_name:
        raise ProfileError("INVALID_LOCATION", "Select or enter a district before a locality.")

    if locality_name:
        locality = db.session.scalar(
            select(Locality).where(
                Locality.district_id == district.id,
                Locality.normalized_name == _normalized(locality_name),
            )
        )
        if locality is None:
            locality = Locality(
                district_id=district.id,
                name=locality_name,
                normalized_name=_normalized(locality_name),
            )
            db.session.add(locality)
            db.session.flush()

    profile.country_code = country_code
    profile.region = region
    profile.district = district
    profile.locality = locality


def _replace_interests(profile, interests):
    if not isinstance(interests, (list, tuple)):
        raise ProfileError("INVALID_INTERESTS", "Professional interests must be a list.")
    if len(interests) > 20:
        raise ProfileError("TOO_MANY_INTERESTS", "You can add up to 20 interests.")
    normalized = {}
    for value in interests:
        name = _clean_text(value, "Interest", 100)
        if name:
            normalized.setdefault(_normalized(name), name)

    profile.interests.clear()
    for name in normalized.values():
        interest = _get_or_create_named(ProfessionalInterest, name)
        profile.interests.append(ProfileInterest(interest=interest))


def _update_boolean(profile, payload, field):
    if field not in payload:
        return
    setattr(profile, field, _as_boolean(payload[field], field))


def _update_profile(user, payload):
    if not isinstance(payload, dict):
        raise ProfileError("INVALID_PROFILE", "Profile data must be an object.")
    profile = get_or_create_profile(user)

    fields = {
        "headline": ("headline", 160),
        "about": ("about", 5000),
        "phone_number": ("phone_number", 40),
    }
    for key, (field, limit) in fields.items():
        if key in payload:
            setattr(profile, field, _clean_text(payload[key], key.replace("_", " ").title(), limit))

    if "visibility" in payload:
        visibility = payload["visibility"]
        if not isinstance(visibility, str) or visibility not in {"public", "private"}:
            raise ProfileError("INVALID_VISIBILITY", "Visibility must be public or private.")
        profile.visibility = visibility

    if "availability" in payload:
        availability = payload["availability"]
        if not isinstance(availability, str) or availability not in AVAILABILITY_OPTIONS:
            raise ProfileError("INVALID_AVAILABILITY", "Select a supported availability option.")
        profile.availability = availability

    for field in (
        "show_location",
        "show_phone_number",
        "show_skills",
        "show_employment",
        "show_education",
        "show_certifications",
        "show_projects",
    ):
        _update_boolean(profile, payload, field)

    _location_from_payload(profile, payload)

    if "industry_name" in payload:
        name = _clean_text(payload["industry_name"], "Industry", 100)
        industry = _get_or_create_named(Industry, name) if name else None
        profile.industry = industry

    if "interests" in payload:
        _replace_interests(profile, payload["interests"])

    if "employment_preferences" in payload:
        preferences = payload["employment_preferences"]
        if not isinstance(preferences, (list, tuple, set)):
            raise ProfileError("INVALID_PREFERENCES", "Employment preferences must be a list.")
        values = set()
        for preference in preferences:
            preference = _clean_text(preference, "Employment preference", 32, required=True)
            values.add(preference)
        invalid = values - EMPLOYMENT_TYPES
        if invalid:
            raise ProfileError("INVALID_PREFERENCES", "Select supported employment preferences.")
        profile.employment_preferences.clear()
        profile.employment_preferences.extend(
            EmploymentPreference(preference=value) for value in sorted(values)
        )

    try:
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise ProfileError("PROFILE_CONFLICT", "The profile data conflicts with an existing record.", 409) from error
    return profile


def update_profile(user, payload):
    try:
        return _update_profile(user, payload)
    except ProfileError:
        db.session.rollback()
        raise
    except IntegrityError as error:
        db.session.rollback()
        raise ProfileError(
            "PROFILE_CONFLICT",
            "The profile data conflicts with an existing record.",
            409,
        ) from error


def profile_completion(profile):
    has_location = bool(profile.region_id or profile.country_code != "GH")
    has_evidence = bool(
        profile.employment_history
        or profile.projects
        or profile.certifications
        or profile.education_history
    )
    checks = (
        (bool(profile.user.full_name.strip()), "Add your full name."),
        (bool(profile.headline), "Add a professional headline."),
        (bool(profile.about), "Write a short professional summary."),
        (has_location, "Add your country or Ghana region."),
        (bool(profile.skills), "Add at least one skill."),
        (
            has_evidence,
            "Add work experience, a project, a certification, or education.",
        ),
    )
    missing = [guidance for complete, guidance in checks if not complete]
    completed = len(checks) - len(missing)
    return {
        "percentage": round(completed * 100 / len(checks)),
        "missing": missing,
        "complete": not missing,
    }


def _section_values(profile, section, owner):
    if section == "skills":
        if not owner and not profile.show_skills:
            return []
        return [
            {
                "id": item.id,
                "name": item.skill.name,
                "category": item.skill.category,
                "proficiency": item.proficiency,
                "years_experience": item.years_experience,
                "featured": item.featured,
            }
            for item in profile.skills
        ]
    if section == "employment":
        if not owner and not profile.show_employment:
            return []
        return [
            {
                "id": item.id,
                "title": item.title,
                "organization": item.organization,
                "employment_type": item.employment_type,
                "location": item.location,
                "description": item.description,
                "start_date": item.start_date.isoformat() if item.start_date else None,
                "end_date": item.end_date.isoformat() if item.end_date else None,
                "currently_working": item.currently_working,
            }
            for item in profile.employment_history
        ]
    if section == "education":
        if not owner and not profile.show_education:
            return []
        return [
            {
                "id": item.id,
                "institution": item.institution,
                "qualification": item.qualification,
                "field_of_study": item.field_of_study,
                "description": item.description,
                "start_date": item.start_date.isoformat() if item.start_date else None,
                "end_date": item.end_date.isoformat() if item.end_date else None,
            }
            for item in profile.education_history
        ]
    if section == "certifications":
        if not owner and not profile.show_certifications:
            return []
        return [
            {
                "id": item.id,
                "name": item.name,
                "issuer": item.issuer,
                "issue_date": item.issue_date.isoformat() if item.issue_date else None,
                "expiry_date": item.expiry_date.isoformat() if item.expiry_date else None,
                "credential_url": item.credential_url,
                "credential_id": item.credential_id,
            }
            for item in profile.certifications
        ]
    if section == "projects":
        if not owner and not profile.show_projects:
            return []
        return [
            {
                "id": item.id,
                "title": item.title,
                "role": item.role,
                "description": item.description,
                "project_url": item.project_url,
                "start_date": item.start_date.isoformat() if item.start_date else None,
                "end_date": item.end_date.isoformat() if item.end_date else None,
                "featured": item.featured,
            }
            for item in profile.projects
        ]
    if section == "languages":
        return [
            {
                "id": item.id,
                "name": item.language.name,
                "proficiency": item.proficiency,
            }
            for item in profile.languages
        ]
    raise ProfileError("UNKNOWN_SECTION", "Unknown profile section.", 404)


def serialize_profile(profile, owner=False):
    user = profile.user
    region = profile.region
    district = profile.district
    locality = profile.locality
    result = {
        "user_id": user.id,
        "full_name": user.full_name,
        "headline": profile.headline,
        "about": profile.about,
        "visibility": profile.visibility,
        "availability": profile.availability,
        "country_code": None,
        "industry": profile.industry.name if profile.industry else None,
        "interests": [item.interest.name for item in profile.interests],
        "location": None,
        "phone_number": None,
        "profile_photo_url": None,
        "cover_photo_url": None,
        "skills": _section_values(profile, "skills", owner),
        "employment_history": _section_values(profile, "employment", owner),
        "education_history": _section_values(profile, "education", owner),
        "certifications": _section_values(profile, "certifications", owner),
        "projects": _section_values(profile, "projects", owner),
        "languages": _section_values(profile, "languages", owner),
        "employment_preferences": (
            [item.preference for item in profile.employment_preferences]
            if owner or profile.show_employment
            else []
        ),
    }
    if owner or profile.show_location:
        result["country_code"] = profile.country_code
        result["location"] = {
            "country_code": profile.country_code,
            "region": region.name if region else None,
            "district": district.name if district else None,
            "locality": locality.name if locality else None,
        }
    if owner or profile.show_phone_number:
        result["phone_number"] = profile.phone_number
    if profile.profile_photo_key:
        filename = profile.profile_photo_key.rsplit("/", 1)[-1]
        result["profile_photo_url"] = url_for(
            "profiles.profile_media",
            user_id=user.id,
            slot="profile",
            filename=filename,
        )
    if profile.cover_photo_key:
        filename = profile.cover_photo_key.rsplit("/", 1)[-1]
        result["cover_photo_url"] = url_for(
            "profiles.profile_media",
            user_id=user.id,
            slot="cover",
            filename=filename,
        )
    return result


def _owned_record(user, model, record_id):
    profile = get_or_create_profile(user)
    item = db.session.scalar(
        select(model).where(model.id == record_id, model.profile_id == profile.id)
    )
    if item is None:
        raise ProfileError("RECORD_NOT_FOUND", "Profile record not found.", 404)
    return profile, item


def _parse_date(value, field):
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as error:
            raise ProfileError("INVALID_DATE", f"{field} must be an ISO date.") from error
    raise ProfileError("INVALID_DATE", f"{field} must be an ISO date.")


def _validated_url(value, field):
    value = _clean_text(value, field, 500)
    if value:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ProfileError("INVALID_URL", f"{field} must be a valid HTTP or HTTPS URL.")
    return value


def _save_record(user, section, payload, record_id=None):
    profile = get_or_create_profile(user)
    model = RECORD_MODELS[section]
    item = None
    is_new = record_id is None
    if not is_new:
        profile, item = _owned_record(user, model, record_id)
    elif section == "languages":
        raise ProfileError("UNSUPPORTED_OPERATION", "Use the language assignment service.")
    else:
        item = model(profile_id=profile.id)

    if section == "employment":
        item.title = _clean_text(payload.get("title"), "Job title", 160, required=True)
        item.organization = _clean_text(
            payload.get("organization"), "Organization", 160, required=True
        )
        item.employment_type = _clean_text(payload.get("employment_type"), "Employment type", 32)
        if item.employment_type and item.employment_type not in EMPLOYMENT_TYPES:
            raise ProfileError("INVALID_EMPLOYMENT_TYPE", "Select a supported employment type.")
        item.location = _clean_text(payload.get("location"), "Work location", 160)
        item.description = _clean_text(payload.get("description"), "Description", 5000)
        item.start_date = _parse_date(payload.get("start_date"), "Start date")
        item.end_date = _parse_date(payload.get("end_date"), "End date")
        if (
            item.start_date is not None
            and item.end_date is not None
            and item.end_date < item.start_date
        ):
            raise ProfileError("INVALID_DATES", "End date cannot be before the start date.")
        item.currently_working = _as_boolean(
            payload.get("currently_working", False),
            "currently_working",
        )
        if item.currently_working and item.end_date is not None:
            raise ProfileError("INVALID_DATES", "Current employment cannot have an end date.")
    elif section == "education":
        item.institution = _clean_text(
            payload.get("institution"), "Institution", 160, required=True
        )
        item.qualification = _clean_text(payload.get("qualification"), "Qualification", 160)
        item.field_of_study = _clean_text(payload.get("field_of_study"), "Field of study", 160)
        item.description = _clean_text(payload.get("description"), "Description", 5000)
        item.start_date = _parse_date(payload.get("start_date"), "Start date")
        item.end_date = _parse_date(payload.get("end_date"), "End date")
        if (
            item.start_date is not None
            and item.end_date is not None
            and item.end_date < item.start_date
        ):
            raise ProfileError("INVALID_DATES", "End date cannot be before the start date.")
    elif section == "certifications":
        item.name = _clean_text(payload.get("name"), "Certification name", 160, required=True)
        item.issuer = _clean_text(payload.get("issuer"), "Issuing organization", 160, required=True)
        item.issue_date = _parse_date(payload.get("issue_date"), "Issue date")
        item.expiry_date = _parse_date(payload.get("expiry_date"), "Expiry date")
        if (
            item.issue_date is not None
            and item.expiry_date is not None
            and item.expiry_date < item.issue_date
        ):
            raise ProfileError(
                "INVALID_DATES",
                "Expiry date cannot be before the issue date.",
            )
        item.credential_url = _validated_url(payload.get("credential_url"), "Credential URL")
        item.credential_id = _clean_text(payload.get("credential_id"), "Credential ID", 120)
    elif section == "projects":
        item.title = _clean_text(payload.get("title"), "Project title", 160, required=True)
        item.role = _clean_text(payload.get("role"), "Your role", 120)
        item.description = _clean_text(payload.get("description"), "Description", 5000)
        item.project_url = _validated_url(payload.get("project_url"), "Project URL")
        item.start_date = _parse_date(payload.get("start_date"), "Start date")
        item.end_date = _parse_date(payload.get("end_date"), "End date")
        if (
            item.start_date is not None
            and item.end_date is not None
            and item.end_date < item.start_date
        ):
            raise ProfileError(
                "INVALID_DATES",
                "End date cannot be before the start date.",
            )
        item.featured = _as_boolean(payload.get("featured", False), "featured")

    if is_new:
        db.session.add(item)
    try:
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise ProfileError("INVALID_RECORD", "The profile record is inconsistent.", 400) from error
    return item


def save_employment(user, payload, record_id=None):
    return _save_record_safely(user, "employment", payload, record_id)


def save_education(user, payload, record_id=None):
    return _save_record_safely(user, "education", payload, record_id)


def save_certification(user, payload, record_id=None):
    return _save_record_safely(user, "certifications", payload, record_id)


def save_project(user, payload, record_id=None):
    return _save_record_safely(user, "projects", payload, record_id)


def _save_record_safely(user, section, payload, record_id):
    try:
        return _save_record(user, section, payload, record_id)
    except ProfileError:
        db.session.rollback()
        raise


def _as_boolean(value, field):
    if isinstance(value, str):
        if value.lower() in {"1", "true", "on", "yes"}:
            return True
        if value.lower() in {"0", "false", "off", "no", ""}:
            return False
    if isinstance(value, bool):
        return value
    raise ProfileError("INVALID_FIELD", f"{field} must be a boolean.")


def delete_profile_record(user, section, record_id):
    model = RECORD_MODELS.get(section)
    if model is None:
        raise ProfileError("UNKNOWN_SECTION", "Unknown profile section.", 404)
    _, item = _owned_record(user, model, record_id)
    db.session.delete(item)
    db.session.commit()


def get_profile_record(user, section, record_id):
    model = RECORD_MODELS.get(section)
    if model is None:
        raise ProfileError("UNKNOWN_SECTION", "Unknown profile section.", 404)
    _, item = _owned_record(user, model, record_id)
    return item


def _add_skill(user, name, proficiency, years_experience=None, category=None, featured=False):
    profile = get_or_create_profile(user)
    name = _clean_text(name, "Skill", 100, required=True)
    proficiency = _clean_text(proficiency, "Proficiency", 16, required=True)
    if proficiency not in SKILL_LEVELS:
        raise ProfileError("INVALID_PROFICIENCY", "Select a supported proficiency level.")
    if years_experience in ("", None):
        years = None
    else:
        try:
            years = int(years_experience)
        except (TypeError, ValueError) as error:
            raise ProfileError("INVALID_EXPERIENCE", "Years of experience must be a number.") from error
        if years < 0 or years > 80:
            raise ProfileError("INVALID_EXPERIENCE", "Years of experience must be from 0 to 80.")
    featured = _as_boolean(featured, "featured")
    if category is not None:
        category = _clean_text(category, "Skill category", 100)
    if featured and sum(1 for item in profile.skills if item.featured) >= 5:
        raise ProfileError("TOO_MANY_FEATURED_SKILLS", "You can feature up to five skills.")

    normalized_name = _normalized(name)
    skill = db.session.scalar(select(Skill).where(Skill.normalized_name == normalized_name))
    if skill is None:
        skill = _get_or_create_named(Skill, name)
    if any(item.skill_id == skill.id for item in profile.skills):
        raise ProfileError("DUPLICATE_SKILL", "This skill is already on your profile.", 409)
    if category and not skill.category:
        skill.category = category

    association = ProfileSkill(
        profile=profile,
        skill=skill,
        proficiency=proficiency,
        years_experience=years,
        featured=featured,
    )
    db.session.add(association)
    try:
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise ProfileError("DUPLICATE_SKILL", "This skill is already on your profile.", 409) from error
    return association


def add_skill(user, name, proficiency, years_experience=None, category=None, featured=False):
    try:
        return _add_skill(user, name, proficiency, years_experience, category, featured)
    except ProfileError:
        db.session.rollback()
        raise


def remove_skill(user, association_id):
    _, item = _owned_record(user, ProfileSkill, association_id)
    db.session.delete(item)
    db.session.commit()


def _add_language(user, name, proficiency):
    profile = get_or_create_profile(user)
    name = _clean_text(name, "Language", 80, required=True)
    proficiency = _clean_text(proficiency, "Language proficiency", 20, required=True)
    if proficiency not in LANGUAGE_LEVELS:
        raise ProfileError("INVALID_PROFICIENCY", "Select a supported language proficiency.")
    language = _get_or_create_named(Language, name)
    if any(item.language_id == language.id for item in profile.languages):
        raise ProfileError("DUPLICATE_LANGUAGE", "This language is already listed.", 409)
    item = ProfileLanguage(profile=profile, language=language, proficiency=proficiency)
    db.session.add(item)
    try:
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise ProfileError("DUPLICATE_LANGUAGE", "This language is already listed.", 409) from error
    return item


def add_language(user, name, proficiency):
    try:
        return _add_language(user, name, proficiency)
    except ProfileError:
        db.session.rollback()
        raise


def update_language(user, record_id, name, proficiency):
    try:
        _, item = _owned_record(user, ProfileLanguage, record_id)
        name = _clean_text(name, "Language", 80, required=True)
        proficiency = _clean_text(proficiency, "Language proficiency", 20, required=True)
        if proficiency not in LANGUAGE_LEVELS:
            raise ProfileError("INVALID_PROFICIENCY", "Select a supported language proficiency.")
        language = _get_or_create_named(Language, name)
        duplicate = db.session.scalar(
            select(ProfileLanguage).where(
                ProfileLanguage.profile_id == item.profile_id,
                ProfileLanguage.language_id == language.id,
                ProfileLanguage.id != item.id,
            )
        )
        if duplicate is not None:
            raise ProfileError("DUPLICATE_LANGUAGE", "This language is already listed.", 409)
        item.language = language
        item.proficiency = proficiency
        db.session.commit()
        return item
    except ProfileError:
        db.session.rollback()
        raise
    except IntegrityError as error:
        db.session.rollback()
        raise ProfileError("DUPLICATE_LANGUAGE", "This language is already listed.", 409) from error


def upload_profile_image(user, slot, uploaded_file):
    if slot not in {"profile", "cover"}:
        raise ProfileError("INVALID_MEDIA_SLOT", "Choose profile or cover media.")
    profile = get_or_create_profile(user)
    try:
        key, _ = store_profile_image(profile.id, slot, uploaded_file)
    except MediaValidationError as error:
        raise ProfileError("INVALID_IMAGE", str(error), 400) from error

    field = "profile_photo_key" if slot == "profile" else "cover_photo_key"
    old_key = getattr(profile, field)
    setattr(profile, field, key)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        delete_profile_image(key)
        raise
    if old_key:
        delete_profile_image(old_key)
    return profile


def delete_owned_media(user, slot):
    profile = get_or_create_profile(user)
    if slot not in {"profile", "cover"}:
        raise ProfileError("INVALID_MEDIA_SLOT", "Choose profile or cover media.")
    field = "profile_photo_key" if slot == "profile" else "cover_photo_key"
    key = getattr(profile, field)
    setattr(profile, field, None)
    db.session.commit()
    if key:
        delete_profile_image(key)
    return profile


def media_key_for_profile(profile, slot, filename):
    field = "profile_photo_key" if slot == "profile" else "cover_photo_key"
    key = getattr(profile, field)
    if key and key.rsplit("/", 1)[-1] == filename:
        return key
    return None