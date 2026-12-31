import re
from urllib.parse import urlsplit

from email_validator import EmailNotValidError, validate_email
from flask import current_app
from sqlalchemy import case, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models.identity import User
from app.models.organizations import Organization, OrganizationMembership
from app.models.professional import District, GhanaRegion, Industry, Locality
from app.services.activity_service import RateLimitExceeded, consume_rate_limit, record_activity
from app.services.media_service import (
    MediaValidationError,
    delete_profile_image,
    open_profile_image,
    store_organization_image,
    validate_organization_image,
)
from app.services.notification_service import notify


ORGANIZATION_TYPES = {
    "company",
    "nonprofit",
    "government",
    "education",
    "cooperative",
    "sole_proprietorship",
    "other",
}
ORGANIZATION_SIZES = {"1-10", "11-50", "51-200", "201-500", "501-1000", "1000+"}
MEMBERSHIP_ROLES = {"owner", "admin", "recruiter", "member"}
RECRUITMENT_ROLES = {"owner", "admin", "recruiter"}


class OrganizationError(ValueError):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _clean(value, label, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise OrganizationError("INVALID_FIELD", f"{label} must be text.")
    value = value.strip()
    if required and not value:
        raise OrganizationError("REQUIRED_FIELD", f"{label} is required.")
    if len(value) > limit:
        raise OrganizationError("FIELD_TOO_LONG", f"{label} must be {limit} characters or fewer.")
    return value or None


def _organization_name(name):
    normalized = re.sub(r"\s+", " ", name.strip()).casefold()
    slug = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")
    if not slug:
        raise OrganizationError("INVALID_NAME", "Organization name must contain letters or numbers.")
    return re.sub(r"\s+", " ", name.strip()), normalized, slug[:180]


def _website(value):
    website = _clean(value, "Website", 500)
    if website:
        try:
            parsed = urlsplit(website)
            hostname = parsed.hostname
            parsed.port
        except ValueError as error:
            raise OrganizationError("INVALID_WEBSITE", "Website must be a valid HTTP or HTTPS URL.") from error
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.netloc
            or not hostname
            or parsed.username is not None
            or parsed.password is not None
            or any(character in website for character in "\r\n\t")
        ):
            raise OrganizationError("INVALID_WEBSITE", "Website must be an HTTP or HTTPS URL.")
    return website


def safe_organization_website(value):
    try:
        return _website(value)
    except OrganizationError:
        return None


def _location_values(payload, current=None):
    current = current or {}
    region_code = payload.get("region_code", current.get("region_code"))
    district_id = payload.get("district_id", current.get("district_id"))
    locality_id = payload.get("locality_id", current.get("locality_id"))
    if region_code in (None, ""):
        if district_id or locality_id:
            raise OrganizationError("INVALID_LOCATION", "Select a region before a district or locality.")
        return {"region_id": None, "district_id": None, "locality_id": None}

    region = db.session.scalar(
        select(GhanaRegion).where(GhanaRegion.code == str(region_code).strip().upper())
    )
    if region is None:
        raise OrganizationError("INVALID_REGION", "Select a supported Ghana region.")
    district = None
    locality = None
    if district_id not in (None, ""):
        try:
            district_id = int(district_id)
        except (TypeError, ValueError) as error:
            raise OrganizationError("INVALID_DISTRICT", "Select a valid district.") from error
        district = db.session.scalar(
            select(District).where(
                District.id == district_id,
                District.region_id == region.id,
            )
        )
        if district is None:
            raise OrganizationError("INVALID_DISTRICT", "Select a district in the chosen region.")
    if locality_id not in (None, ""):
        if district is None:
            raise OrganizationError("INVALID_LOCALITY", "Select a district before a locality.")
        try:
            locality_id = int(locality_id)
        except (TypeError, ValueError) as error:
            raise OrganizationError("INVALID_LOCALITY", "Select a valid locality.") from error
        locality = db.session.scalar(
            select(Locality).where(
                Locality.id == locality_id,
                Locality.district_id == district.id,
            )
        )
        if locality is None:
            raise OrganizationError("INVALID_LOCALITY", "Select a locality in the chosen district.")
    return {
        "region_id": region.id,
        "district_id": district.id if district else None,
        "locality_id": locality.id if locality else None,
    }


def _organization_fields(payload, current=None):
    current = current or {}
    name_value = payload.get("name", current.get("name"))
    name = _clean(name_value, "Organization name", 160, required=True)
    clean_name, normalized_name, slug = _organization_name(name)
    type_value = payload.get("organization_type", current.get("organization_type", "company"))
    if type_value not in ORGANIZATION_TYPES:
        raise OrganizationError("INVALID_ORGANIZATION_TYPE", "Select a supported organization type.")
    size = payload.get("size", current.get("size"))
    if size not in (None, "") and size not in ORGANIZATION_SIZES:
        raise OrganizationError("INVALID_ORGANIZATION_SIZE", "Select a supported organization size.")
    year = payload.get("year_established", current.get("year_established"))
    if year not in (None, ""):
        try:
            year = int(year)
        except (TypeError, ValueError) as error:
            raise OrganizationError("INVALID_YEAR", "Year established must be a valid year.") from error
        if not 1800 <= year <= 2200:
            raise OrganizationError("INVALID_YEAR", "Year established must be between 1800 and 2200.")
    else:
        year = None
    visibility = payload.get("visibility", current.get("visibility", "public"))
    if visibility not in {"public", "private"}:
        raise OrganizationError("INVALID_VISIBILITY", "Visibility must be public or private.")
    industry_id = payload.get("industry_id", current.get("industry_id"))
    if industry_id not in (None, ""):
        try:
            industry_id = int(industry_id)
        except (TypeError, ValueError) as error:
            raise OrganizationError("INVALID_INDUSTRY", "Select a valid industry.") from error
        if db.session.get(Industry, industry_id) is None:
            raise OrganizationError("INVALID_INDUSTRY", "Select a valid industry.")
    else:
        industry_id = None
    contact_email = _clean(
        payload.get("contact_email", current.get("contact_email")),
        "Contact email",
        254,
    )
    if contact_email:
        try:
            contact_email = validate_email(
                contact_email,
                check_deliverability=False,
            ).normalized
        except EmailNotValidError as error:
            raise OrganizationError("INVALID_CONTACT_EMAIL", "Enter a valid contact email address.") from error
    country_code = _clean(
        payload.get("country_code", current.get("country_code", "GH")),
        "Country code",
        2,
        required=True,
    ).upper()
    if not re.fullmatch(r"[A-Z]{2}", country_code):
        raise OrganizationError("INVALID_COUNTRY", "Country code must contain two letters.")
    location = _location_values(payload, current)
    return {
        "name": clean_name,
        "normalized_name": normalized_name,
        "slug": slug,
        "description": _clean(
            payload.get("description", current.get("description")),
            "Description",
            10000,
        ),
        "organization_type": type_value,
        "website": _website(payload.get("website", current.get("website"))),
        "contact_email": contact_email,
        "contact_phone": _clean(
            payload.get("contact_phone", current.get("contact_phone")),
            "Contact phone",
            40,
        ),
        "size": size or None,
        "year_established": year,
        "visibility": visibility,
        "industry_id": industry_id,
        "country_code": country_code,
        **location,
    }


def create_organization(user, payload):
    if user is None or not user.is_active:
        raise OrganizationError("ACCOUNT_UNAVAILABLE", "An active account is required.", 403)
    if not isinstance(payload, dict):
        raise OrganizationError("INVALID_PAYLOAD", "Organization details are required.")
    try:
        consume_rate_limit(
            user,
            "organization_create",
            current_app.config.get("RATE_LIMIT_ORGANIZATION_CREATION", 5),
            3600,
        )
    except RateLimitExceeded as error:
        raise OrganizationError("RATE_LIMITED", str(error), 429) from error
    fields = _organization_fields(payload)
    organization = Organization(**fields)
    membership = OrganizationMembership(
        organization=organization,
        user_id=user.id,
        role="owner",
        active=True,
    )
    db.session.add_all([organization, membership])
    try:
        db.session.flush()
        record_activity(user.id, "organization_created", "organization", organization.id)
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise OrganizationError(
            "ORGANIZATION_EXISTS",
            "An organization with this name already exists.",
            409,
        ) from error
    return organization


def get_membership(user_id, organization_id):
    return db.session.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.active.is_(True),
        )
    )


def require_membership(user, organization_id, roles=None):
    membership = get_membership(user.id, organization_id)
    if membership is None:
        raise OrganizationError("ORGANIZATION_ACCESS_DENIED", "Organization access is required.", 403)
    if roles is not None and membership.role not in roles:
        raise OrganizationError("ORGANIZATION_PERMISSION_DENIED", "You do not have permission for this action.", 403)
    return membership


def get_organization(organization_id, viewer=None):
    organization = db.session.get(Organization, organization_id)
    if organization is None:
        raise OrganizationError("ORGANIZATION_NOT_FOUND", "Organization not found.", 404)
    is_member = viewer is not None and viewer.is_authenticated and get_membership(
        viewer.id, organization.id
    ) is not None
    if organization.visibility != "public" and not is_member:
        raise OrganizationError("ORGANIZATION_NOT_FOUND", "Organization not found.", 404)
    return organization


def get_public_organization_by_slug(slug):
    organization = db.session.scalar(
        select(Organization).where(
            Organization.slug == slug,
            Organization.visibility == "public",
        )
    )
    return organization


def update_organization(user, organization_id, payload):
    require_membership(user, organization_id, {"owner", "admin"})
    organization = db.session.get(Organization, organization_id)
    if not isinstance(payload, dict):
        raise OrganizationError("INVALID_PAYLOAD", "Organization details are required.")
    current = {
        key: getattr(organization, key)
        for key in (
            "name",
            "description",
            "organization_type",
            "website",
            "contact_email",
            "contact_phone",
            "size",
            "year_established",
            "visibility",
            "industry_id",
            "country_code",
            "region_id",
            "district_id",
            "locality_id",
        )
    }
    if organization.region:
        current["region_code"] = organization.region.code
    fields = _organization_fields(payload, current)
    for key, value in fields.items():
        setattr(organization, key, value)
    record_activity(user.id, "organization_updated", "organization", organization.id)
    try:
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise OrganizationError(
            "ORGANIZATION_EXISTS",
            "An organization with this name already exists.",
            409,
        ) from error
    return organization


def add_member(actor, organization_id, email, role):
    require_membership(actor, organization_id, {"owner", "admin"})
    if role not in {"admin", "recruiter", "member"}:
        raise OrganizationError("INVALID_MEMBER_ROLE", "Select a supported member role.")
    actor_membership = get_membership(actor.id, organization_id)
    if role == "admin" and actor_membership.role != "owner":
        raise OrganizationError("ORGANIZATION_PERMISSION_DENIED", "Only an owner can appoint an administrator.", 403)
    email = email.strip().casefold() if isinstance(email, str) else ""
    member = db.session.scalar(select(User).where(User.email == email, User.account_active.is_(True)))
    if member is None or not member.is_active:
        raise OrganizationError("MEMBER_NOT_FOUND", "An active, verified account is required.", 404)
    membership = db.session.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == member.id,
        )
    )
    if membership is not None and membership.active:
        raise OrganizationError("MEMBER_EXISTS", "This person is already a member.", 409)
    if membership is None:
        membership = OrganizationMembership(
            organization_id=organization_id,
            user_id=member.id,
            role=role,
            active=True,
        )
        db.session.add(membership)
    else:
        membership.role = role
        membership.active = True
    try:
        db.session.flush()
        record_activity(
            actor.id,
            "organization_member_added",
            "organization",
            organization_id,
            {"member_id": member.id, "role": role},
        )
        notify(
            member.id,
            actor.id,
            "organization_member_added",
            "organization",
            organization_id,
            "You were added to an organization.",
        )
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise OrganizationError("MEMBER_EXISTS", "This person is already a member.", 409) from error
    return membership


def change_member_role(actor, organization_id, membership_id, role):
    require_membership(actor, organization_id, {"owner"})
    if role not in {"admin", "recruiter", "member"}:
        raise OrganizationError("INVALID_MEMBER_ROLE", "Select a supported member role.")
    membership = db.session.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.id == membership_id,
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.active.is_(True),
        )
    )
    if membership is None or membership.role == "owner":
        raise OrganizationError("MEMBER_NOT_FOUND", "Organization member not found.", 404)
    if membership.role == role:
        return membership
    previous_role = membership.role
    membership.role = role
    record_activity(actor.id, "organization_member_role_changed", "organization", organization_id, {"member_id": membership.user_id, "role": role})
    notify(
        membership.user_id,
        actor.id,
        "organization_member_role_changed",
        "organization",
        organization_id,
        f"Your organization role changed from {previous_role} to {role}.",
    )
    db.session.commit()
    return membership


def remove_member(actor, organization_id, membership_id):
    actor_membership = require_membership(actor, organization_id, {"owner", "admin"})
    membership = db.session.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.id == membership_id,
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.active.is_(True),
        )
    )
    if membership is None or membership.role == "owner":
        raise OrganizationError("MEMBER_NOT_FOUND", "Organization member not found.", 404)
    if membership.role == "admin" and actor_membership.role != "owner":
        raise OrganizationError("ORGANIZATION_PERMISSION_DENIED", "Only the owner can remove an administrator.", 403)
    membership.active = False
    record_activity(actor.id, "organization_member_removed", "organization", organization_id, {"member_id": membership.user_id})
    notify(
        membership.user_id,
        actor.id,
        "organization_member_removed",
        "organization",
        organization_id,
        "Your organization membership was removed.",
    )
    db.session.commit()


def list_members(actor, organization_id):
    require_membership(actor, organization_id)
    return db.session.scalars(
        select(OrganizationMembership)
        .options(joinedload(OrganizationMembership.user))
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.active.is_(True),
        )
        .order_by(OrganizationMembership.role, OrganizationMembership.created_at)
    ).all()


def list_user_organizations(user):
    return db.session.scalars(
        select(Organization)
        .join(OrganizationMembership)
        .where(
            OrganizationMembership.user_id == user.id,
            OrganizationMembership.active.is_(True),
        )
        .order_by(Organization.name)
    ).all()


def list_user_organization_memberships(user):
    organization = OrganizationMembership.organization
    return db.session.scalars(
        select(OrganizationMembership)
        .join(organization)
        .options(
            joinedload(OrganizationMembership.organization).joinedload(Organization.industry),
            joinedload(OrganizationMembership.organization).joinedload(Organization.region),
            joinedload(OrganizationMembership.organization).joinedload(Organization.district),
            joinedload(OrganizationMembership.organization).joinedload(Organization.locality),
        )
        .where(
            OrganizationMembership.user_id == user.id,
            OrganizationMembership.active.is_(True),
        )
        .order_by(Organization.name, Organization.id)
    ).all()


def search_public_organizations(
    *,
    query=None,
    organization_type=None,
    industry_id=None,
    industry=None,
    region_code=None,
    location=None,
    page=1,
    per_page=12,
):
    statement = (
        select(Organization)
        .options(
            selectinload(Organization.industry),
            selectinload(Organization.region),
            selectinload(Organization.district),
            selectinload(Organization.locality),
        )
        .where(Organization.visibility == "public")
    )
    if query:
        escaped_query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped_query}%"
        statement = statement.where(
            or_(
                Organization.name.ilike(pattern, escape="\\"),
                Organization.description.ilike(pattern, escape="\\"),
                Organization.website.ilike(pattern, escape="\\"),
                Organization.industry.has(Industry.name.ilike(pattern, escape="\\")),
                Organization.region.has(GhanaRegion.name.ilike(pattern, escape="\\")),
                Organization.district.has(District.name.ilike(pattern, escape="\\")),
                Organization.locality.has(Locality.name.ilike(pattern, escape="\\")),
            )
        )
    if organization_type:
        if organization_type not in ORGANIZATION_TYPES:
            raise OrganizationError("INVALID_ORGANIZATION_TYPE", "Select a supported organization type.")
        statement = statement.where(Organization.organization_type == organization_type)
    if industry_id is not None:
        statement = statement.where(Organization.industry_id == industry_id)
    if industry:
        escaped_industry = industry.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        statement = statement.where(
            Organization.industry.has(
                Industry.name.ilike(f"%{escaped_industry}%", escape="\\")
            )
        )
    if region_code:
        statement = statement.where(
            Organization.region.has(
                or_(
                    GhanaRegion.code.ilike(region_code),
                    GhanaRegion.name.ilike(f"%{region_code}%"),
                )
            )
        )
    if location:
        escaped_location = location.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped_location}%"
        statement = statement.where(
            or_(
                Organization.country_code.ilike(pattern, escape="\\"),
                Organization.region.has(GhanaRegion.name.ilike(pattern, escape="\\")),
                Organization.district.has(District.name.ilike(pattern, escape="\\")),
                Organization.locality.has(Locality.name.ilike(pattern, escape="\\")),
            )
        )

    ordering = [Organization.name, Organization.id]
    if query:
        escaped_query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        ordering.insert(
            0,
            case(
                (Organization.name.ilike(f"{escaped_query}%", escape="\\"), 0),
                else_=1,
            ),
        )
    return db.paginate(
        statement.order_by(*ordering),
        page=max(1, page),
        per_page=min(50, max(1, per_page)),
        max_per_page=50,
        error_out=False,
    )


def update_organization_image(user, organization_id, slot, uploaded_file):
    require_membership(user, organization_id, {"owner", "admin"})
    organization = db.session.get(Organization, organization_id)
    if slot not in {"logo", "cover"}:
        raise OrganizationError("INVALID_IMAGE_SLOT", "Choose a logo or cover image.")
    old_key = organization.logo_key if slot == "logo" else organization.cover_key
    try:
        new_key, _ = store_organization_image(organization.id, slot, uploaded_file)
        if slot == "logo":
            organization.logo_key = new_key
        else:
            organization.cover_key = new_key
        record_activity(user.id, "organization_image_updated", "organization", organization.id, {"slot": slot})
        db.session.commit()
    except MediaValidationError as error:
        db.session.rollback()
        raise OrganizationError("INVALID_IMAGE", str(error)) from error
    if old_key:
        delete_profile_image(old_key)
    return new_key


def validate_organization_image_upload(uploaded_file):
    try:
        validate_organization_image(uploaded_file)
    except MediaValidationError as error:
        raise OrganizationError("INVALID_IMAGE", str(error)) from error


def organization_image_key(organization_id, slot, viewer=None):
    organization = get_organization(organization_id, viewer)
    key = organization.logo_key if slot == "logo" else organization.cover_key if slot == "cover" else None
    if key is None:
        raise OrganizationError("IMAGE_NOT_FOUND", "Organization image not found.", 404)
    return key


def organization_summary(organization, include_contact=False):
    result = {
        "id": organization.id,
        "name": organization.name,
        "slug": organization.slug,
        "description": organization.description,
        "organization_type": organization.organization_type,
        "industry": organization.industry.name if organization.industry else None,
        "size": organization.size,
        "year_established": organization.year_established,
        "website": organization.website,
        "visibility": organization.visibility,
        "region": organization.region.name if organization.region else None,
        "district": organization.district.name if organization.district else None,
        "locality": organization.locality.name if organization.locality else None,
        "logo_url": f"/organizations/{organization.slug}/media/logo" if organization.logo_key else None,
        "cover_url": f"/organizations/{organization.slug}/media/cover" if organization.cover_key else None,
    }
    if include_contact:
        result.update(
            contact_email=organization.contact_email,
            contact_phone=organization.contact_phone,
        )
    return result


def safe_document_name(filename):
    name = secure_filename(filename or "")
    if not name:
        raise OrganizationError("INVALID_FILE_NAME", "Document filename is invalid.")
    return name[:255]
