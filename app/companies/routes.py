from flask import abort, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_, select

from app.companies import companies_bp
from app.companies.services import (
    ORGANIZATION_TYPES,
    OrganizationError,
    add_member,
    change_member_role,
    create_organization,
    get_membership,
    get_organization,
    get_public_organization_by_slug,
    list_members,
    list_user_organization_memberships,
    list_user_organizations,
    open_profile_image,
    organization_image_key,
    organization_summary,
    require_membership,
    remove_member,
    safe_organization_website,
    search_public_organizations,
    update_organization,
    update_organization_image,
    validate_organization_image_upload,
)
from app.extensions import db
from app.models.identity import User
from app.models.networking import UserBlock
from app.models.organizations import Organization, OrganizationMembership
from app.models.professional import GhanaRegion, Industry, ProfessionalProfile


def _payload():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else request.form.to_dict()


def _api_error(error):
    return jsonify(error={"code": error.code, "message": str(error)}), error.status_code


def _organization_edit_field(error):
    fields = {
        "INVALID_NAME": "name",
        "ORGANIZATION_EXISTS": "name",
        "INVALID_ORGANIZATION_TYPE": "organization_type",
        "INVALID_ORGANIZATION_SIZE": "size",
        "INVALID_YEAR": "year_established",
        "INVALID_VISIBILITY": "visibility",
        "INVALID_INDUSTRY": "industry_id",
        "INVALID_CONTACT_EMAIL": "contact_email",
        "INVALID_COUNTRY": "country_code",
        "INVALID_WEBSITE": "website",
        "INVALID_REGION": "region_code",
        "INVALID_DISTRICT": "district_id",
        "INVALID_LOCALITY": "locality_id",
    }
    field = fields.get(error.code)
    if field:
        return field
    message = str(error)
    for label, field in (
        ("Organization name", "name"),
        ("Description", "description"),
        ("Website", "website"),
        ("Contact email", "contact_email"),
        ("Contact phone", "contact_phone"),
        ("Country code", "country_code"),
    ):
        if message.startswith(label):
            return field
    if "region" in message.casefold():
        return "region_code"
    if "district" in message.casefold():
        return "district_id"
    if "locality" in message.casefold():
        return "locality_id"
    return None


def _member_json(membership):
    return {
        "id": membership.id,
        "user": {
            "id": membership.user.id,
            "full_name": membership.user.full_name,
        },
        "role": membership.role,
        "created_at": membership.created_at.isoformat() if membership.created_at else None,
    }


@companies_bp.get("/organizations")
def public_organizations():
    industries = db.session.scalars(select(Industry).order_by(Industry.name)).all()
    regions = db.session.scalars(select(GhanaRegion).order_by(GhanaRegion.name)).all()
    industry_ids = {industry.id for industry in industries}
    region_codes = {region.code for region in regions}

    query = (request.args.get("q") or "").strip()[:160]
    organization_type = request.args.get("organization_type", "").strip()
    if organization_type not in ORGANIZATION_TYPES:
        organization_type = None
    industry_id = request.args.get("industry_id", type=int)
    if industry_id not in industry_ids:
        industry_id = None
    region_code = request.args.get("region_code", "").strip().upper()
    if region_code not in region_codes:
        region_code = None

    filters = {
        key: value
        for key, value in {
            "q": query,
            "organization_type": organization_type,
            "industry_id": industry_id,
            "region_code": region_code,
        }.items()
        if value
    }
    organizations = search_public_organizations(
        query=query or None,
        organization_type=organization_type,
        industry_id=industry_id,
        region_code=region_code,
        page=request.args.get("page", 1, type=int),
    )
    return render_template(
        "organizations/index.html",
        organizations=organizations,
        industries=industries,
        regions=regions,
        organization_types=sorted(ORGANIZATION_TYPES),
        filters=filters,
        filters_active=bool(filters),
    )


@companies_bp.route("/organizations/new", methods=["GET", "POST"])
@login_required
def new_organization():
    if request.method == "POST":
        try:
            organization = create_organization(current_user, _payload())
        except OrganizationError as error:
            flash(str(error), "danger")
        else:
            flash("Organization created.", "success")
            return redirect(url_for("companies.dashboard", organization_id=organization.id))
    return render_template(
        "organizations/form.html",
        organization=None,
        industries=db.session.scalars(select(Industry).order_by(Industry.name)).all(),
        regions=db.session.scalars(select(GhanaRegion).order_by(GhanaRegion.name)).all(),
    )


@companies_bp.get("/organizations/<slug>")
def organization_profile(slug):
    organization = get_public_organization_by_slug(slug)
    if organization is None:
        abort(404)
    from app.jobs.services import list_public_organization_jobs

    membership = (
        get_membership(current_user.id, organization.id)
        if current_user.is_authenticated
        else None
    )
    return render_template(
        "organizations/profile.html",
        organization=organization,
        open_jobs=list_public_organization_jobs(organization.id),
        membership=membership,
        website_url=safe_organization_website(organization.website),
    )


@companies_bp.get("/organizations/<int:organization_id>/dashboard")
@login_required
def dashboard(organization_id):
    try:
        organization = get_organization(organization_id, current_user)
        membership = get_membership(current_user.id, organization_id)
        if membership is None:
            abort(404)
    except OrganizationError as error:
        abort(error.status_code)
    from app.jobs.services import (
        JobError,
        list_organization_jobs,
        organization_dashboard_metrics,
    )

    try:
        jobs = list_organization_jobs(current_user, organization_id, per_page=5)
        metrics = organization_dashboard_metrics(current_user, organization_id)
    except JobError as error:
        abort(error.status_code)
    member_count = None
    if membership.role in {"owner", "admin"}:
        member_count = db.session.scalar(
            select(func.count(OrganizationMembership.id)).where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.active.is_(True),
            )
        )
    return render_template(
        "organizations/dashboard.html",
        organization=organization,
        membership=membership,
        jobs=jobs,
        metrics=metrics,
        member_count=member_count,
    )


@companies_bp.get("/organizations/mine")
@login_required
def my_organizations():
    return render_template(
        "organizations/mine.html",
        memberships=list_user_organization_memberships(current_user),
        can_create_organization=current_user.is_active,
    )


@companies_bp.route("/organizations/<int:organization_id>/edit", methods=["GET", "POST"])
@login_required
def edit_organization(organization_id):
    form_values = {}
    field_errors = {}
    try:
        organization = get_organization(organization_id, current_user)
        require_membership(current_user, organization_id, {"owner", "admin"})
        if request.method == "POST":
            form_values = request.form.to_dict()
            uploads = {}
            for slot in ("logo", "cover"):
                uploaded = request.files.get(slot)
                if uploaded and uploaded.filename:
                    try:
                        validate_organization_image_upload(uploaded)
                    except OrganizationError as error:
                        field_errors[slot] = str(error)
                        raise
                    uploads[slot] = uploaded

            organization = update_organization(current_user, organization_id, _payload())
            image_errors = []
            for slot, uploaded in uploads.items():
                try:
                    update_organization_image(current_user, organization_id, slot, uploaded)
                except OrganizationError as error:
                    image_errors.append(f"{slot.title()}: {error}")
            if image_errors:
                flash(
                    "Organization details were saved, but these image changes were not: "
                    + " ".join(image_errors),
                    "warning",
                )
                return redirect(
                    url_for("companies.edit_organization", organization_id=organization.id)
                )
            flash("Organization updated.", "success")
            return redirect(url_for("companies.dashboard", organization_id=organization.id))
    except OrganizationError as error:
        if error.status_code in {403, 404}:
            abort(error.status_code)
        if request.method == "POST":
            flash(str(error), "danger")
            field = _organization_edit_field(error)
            if field and field not in field_errors:
                field_errors[field] = str(error)
    return render_template(
        "organizations/edit.html",
        organization=organization,
        industries=db.session.scalars(select(Industry).order_by(Industry.name)).all(),
        regions=db.session.scalars(select(GhanaRegion).order_by(GhanaRegion.name)).all(),
        form_values=form_values,
        field_errors=field_errors,
    )


@companies_bp.get("/organizations/<int:organization_id>/members")
@login_required
def members_page(organization_id):
    try:
        organization = get_organization(organization_id, current_user)
        members = list_members(current_user, organization_id)
    except OrganizationError as error:
        abort(error.status_code)
    role_order = {"owner": 0, "admin": 1, "recruiter": 2, "member": 3}
    members.sort(
        key=lambda item: (
            role_order.get(item.role, 4),
            item.created_at,
            item.user.full_name.casefold(),
        )
    )
    role_counts = {
        role: sum(member.role == role for member in members)
        for role in ("owner", "admin", "recruiter", "member")
    }

    members_total = len(members)
    search_query = (request.args.get("q") or "").strip()[:120]
    member_user_ids = [member.user_id for member in members]
    public_profiles = []
    if member_user_ids:
        public_profiles = db.session.scalars(
            select(ProfessionalProfile)
            .join(User, ProfessionalProfile.user_id == User.id)
            .where(
                ProfessionalProfile.user_id.in_(member_user_ids),
                ProfessionalProfile.visibility == "public",
                User.account_active.is_(True),
                User.email_verified_at.is_not(None),
                User.suspended_at.is_(None),
            )
        ).all()

    public_profile_ids = [profile.user_id for profile in public_profiles]
    blocked_profile_ids = set()
    if public_profile_ids:
        blocked_pairs = db.session.execute(
            select(UserBlock.blocker_id, UserBlock.blocked_id).where(
                or_(
                    (UserBlock.blocker_id == current_user.id)
                    & UserBlock.blocked_id.in_(public_profile_ids),
                    (UserBlock.blocked_id == current_user.id)
                    & UserBlock.blocker_id.in_(public_profile_ids),
                )
            )
        ).all()
        blocked_profile_ids = {
            blocked_id if blocker_id == current_user.id else blocker_id
            for blocker_id, blocked_id in blocked_pairs
        }

    member_profiles = {}
    for profile in public_profiles:
        if profile.user_id in blocked_profile_ids:
            continue
        photo_url = None
        if profile.profile_photo_key:
            filename = profile.profile_photo_key.rsplit("/", 1)[-1]
            photo_url = url_for(
                "profiles.profile_media",
                user_id=profile.user_id,
                slot="profile",
                filename=filename,
            )
        member_profiles[profile.user_id] = {
            "headline": profile.headline,
            "photo_url": photo_url,
            "profile_url": url_for("profiles.public_profile", user_id=profile.user_id),
        }

    if search_query:
        normalized_query = search_query.casefold()

        def _member_search_text(member):
            profile = member_profiles.get(member.user_id, {})
            return " ".join(
                (
                    member.user.full_name,
                    profile.get("headline") or "",
                    member.role,
                )
            ).casefold()

        members = [
            member
            for member in members
            if normalized_query in _member_search_text(member)
        ]

    return render_template(
        "organizations/members.html",
        organization=organization,
        members=members,
        membership=get_membership(current_user.id, organization_id),
        role_counts=role_counts,
        member_profiles=member_profiles,
        members_total=members_total,
        search_query=search_query,
    )


@companies_bp.post("/organizations/<int:organization_id>/members")
@login_required
def html_add_member(organization_id):
    try:
        add_member(
            current_user,
            organization_id,
            request.form.get("email"),
            request.form.get("role", "member"),
        )
        flash("Organization member added.", "success")
    except OrganizationError as error:
        flash(str(error), "danger")
    return redirect(url_for("companies.members_page", organization_id=organization_id))


@companies_bp.post("/organizations/<int:organization_id>/members/<int:membership_id>/role")
@login_required
def html_change_member_role(organization_id, membership_id):
    try:
        change_member_role(
            current_user,
            organization_id,
            membership_id,
            request.form.get("role"),
        )
        flash("Member role updated.", "success")
    except OrganizationError as error:
        flash(str(error), "danger")
    return redirect(url_for("companies.members_page", organization_id=organization_id))


@companies_bp.post("/organizations/<int:organization_id>/members/<int:membership_id>/remove")
@login_required
def html_remove_member(organization_id, membership_id):
    try:
        remove_member(current_user, organization_id, membership_id)
        flash("Organization member removed.", "success")
    except OrganizationError as error:
        flash(str(error), "danger")
    return redirect(url_for("companies.members_page", organization_id=organization_id))


@companies_bp.get("/organizations/<slug>/media/<slot>")
def public_organization_media(slug, slot):
    organization = get_public_organization_by_slug(slug)
    if organization is None:
        abort(404)
    try:
        key = organization_image_key(organization.id, slot)
        media = open_profile_image(key)
    except OrganizationError as error:
        abort(error.status_code)
    response = send_file(media, mimetype="image/jpeg", conditional=False)
    response.headers["Cache-Control"] = "public, max-age=3600"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@companies_bp.get("/api/v1/organizations")
def api_organizations():
    try:
        page = max(1, int(request.args.get("page", "1")))
        per_page = min(50, max(1, int(request.args.get("per_page", "20"))))
    except (TypeError, ValueError):
        return jsonify(error={"code": "INVALID_PAGINATION", "message": "Invalid page values."}), 400
    results = db.paginate(
        select(Organization)
        .where(Organization.visibility == "public")
        .order_by(Organization.name),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )
    return jsonify(
        organizations=[organization_summary(item, include_contact=True) for item in results.items],
        pagination={"page": results.page, "pages": results.pages, "total": results.total},
    )


@companies_bp.post("/api/v1/organizations")
@login_required
def api_create_organization():
    try:
        organization = create_organization(current_user, _payload())
    except OrganizationError as error:
        return _api_error(error)
    return jsonify(organization=organization_summary(organization, include_contact=True)), 201


@companies_bp.get("/api/v1/organizations/mine")
@login_required
def api_my_organizations():
    return jsonify(
        organizations=[
            {
                **organization_summary(item, include_contact=True),
                "role": get_membership(current_user.id, item.id).role,
            }
            for item in list_user_organizations(current_user)
        ]
    )


@companies_bp.get("/api/v1/organizations/<int:organization_id>")
def api_organization(organization_id):
    try:
        organization = get_organization(
            organization_id,
            current_user if current_user.is_authenticated else None,
        )
    except OrganizationError as error:
        return _api_error(error)
    return jsonify(
        organization=organization_summary(
            organization,
            include_contact=organization.visibility == "public"
            or (
                current_user.is_authenticated
                and get_membership(current_user.id, organization.id) is not None
            ),
        )
    )


@companies_bp.patch("/api/v1/organizations/<int:organization_id>")
@companies_bp.put("/api/v1/organizations/<int:organization_id>")
@login_required
def api_update_organization(organization_id):
    try:
        organization = update_organization(current_user, organization_id, _payload())
    except OrganizationError as error:
        return _api_error(error)
    return jsonify(organization=organization_summary(organization, include_contact=True))


@companies_bp.get("/api/v1/organizations/<int:organization_id>/members")
@login_required
def api_members(organization_id):
    try:
        members = list_members(current_user, organization_id)
    except OrganizationError as error:
        return _api_error(error)
    return jsonify(members=[_member_json(item) for item in members])


@companies_bp.post("/api/v1/organizations/<int:organization_id>/members")
@login_required
def api_add_member(organization_id):
    body = _payload()
    try:
        membership = add_member(
            current_user,
            organization_id,
            body.get("email"),
            body.get("role", "member"),
        )
    except OrganizationError as error:
        return _api_error(error)
    return jsonify(member=_member_json(membership)), 201


@companies_bp.patch("/api/v1/organizations/<int:organization_id>/members/<int:membership_id>")
@login_required
def api_update_member_role(organization_id, membership_id):
    try:
        membership = change_member_role(
            current_user,
            organization_id,
            membership_id,
            _payload().get("role"),
        )
    except OrganizationError as error:
        return _api_error(error)
    return jsonify(member=_member_json(membership))


@companies_bp.delete("/api/v1/organizations/<int:organization_id>/members/<int:membership_id>")
@login_required
def api_remove_member(organization_id, membership_id):
    try:
        remove_member(current_user, organization_id, membership_id)
    except OrganizationError as error:
        return _api_error(error)
    return jsonify(status="removed")


@companies_bp.post("/api/v1/organizations/<int:organization_id>/media/<slot>")
@login_required
def api_upload_organization_image(organization_id, slot):
    try:
        update_organization_image(current_user, organization_id, slot, request.files.get("image"))
    except OrganizationError as error:
        return _api_error(error)
    return jsonify(status="updated", slot=slot), 201


@companies_bp.get("/api/v1/organizations/<int:organization_id>/media/<slot>")
def api_organization_media(organization_id, slot):
    try:
        key = organization_image_key(
            organization_id,
            slot,
            current_user if current_user.is_authenticated else None,
        )
        media = open_profile_image(key)
    except OrganizationError as error:
        return _api_error(error)
    response = send_file(media, mimetype="image/jpeg", conditional=False)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
