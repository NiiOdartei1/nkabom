from flask import (
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import current_user, login_required

from sqlalchemy import and_, case, exists, func, not_, or_, select

from app.extensions import db
from app.models.identity import User
from app.models.networking import Connection, ConnectionRequest, Following, UserBlock
from app.models.organizations import Organization
from app.models.professional import ProfessionalProfile, ProfileSkill
from app.network.services import are_connected, is_blocked_between
from app.profiles import profiles_bp
from app.profiles.forms import (
    CertificationForm,
    EducationForm,
    EmploymentForm,
    LanguageForm,
    ProfileEditForm,
    ProjectForm,
    SkillForm,
)
from app.profiles.services import (
    ProfileError,
    add_language,
    add_skill,
    delete_owned_media,
    delete_profile_record,
    get_owner_profile,
    get_public_profile,
    get_profile_record,
    list_districts,
    list_localities,
    list_regions,
    media_key_for_profile,
    profile_completion,
    remove_skill,
    save_certification,
    save_education,
    save_employment,
    save_project,
    serialize_profile,
    update_profile,
    update_language,
    upload_profile_image,
)
from app.services.media_service import open_profile_image


def _api_error(error):
    return jsonify(error={"code": error.code, "message": str(error)}), error.status_code


def _json_body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _profile_payload(profile, owner=False):
    result = serialize_profile(profile, owner=owner)
    if owner:
        result["completion"] = profile_completion(profile)
    return result


def _photo_url_for(profile):
    if profile is None or not profile.profile_photo_key:
        return None
    filename = profile.profile_photo_key.rsplit("/", 1)[-1]
    return url_for(
        "profiles.profile_media",
        user_id=profile.user_id,
        slot="profile",
        filename=filename,
    )


def _profile_page_context(profile, owner=False, viewer=None):
    target_id = profile.user_id
    viewer_id = viewer.id if (viewer is not None and viewer.is_authenticated) else None

    connection_count = db.session.scalar(
        select(func.count(Connection.id)).where(
            or_(
                Connection.user_low_id == target_id,
                Connection.user_high_id == target_id,
            )
        )
    ) or 0

    relationship = None
    mutual_connections = []
    mutual_count = 0

    if not owner and viewer_id is not None:
        connected = are_connected(viewer_id, target_id)
        incoming_request_id = None
        outgoing_request_id = None
        if not connected:
            incoming_request_id = db.session.scalar(
                select(ConnectionRequest.id).where(
                    ConnectionRequest.requester_id == target_id,
                    ConnectionRequest.recipient_id == viewer_id,
                    ConnectionRequest.status == "pending",
                ).limit(1)
            )
            outgoing_request_id = db.session.scalar(
                select(ConnectionRequest.id).where(
                    ConnectionRequest.requester_id == viewer_id,
                    ConnectionRequest.recipient_id == target_id,
                    ConnectionRequest.status == "pending",
                ).limit(1)
            )
        is_following = db.session.scalar(
            select(Following.id).where(
                Following.follower_id == viewer_id,
                Following.followed_id == target_id,
            ).limit(1)
        ) is not None
        relationship = {
            "is_connected": connected,
            "incoming_request_id": incoming_request_id,
            "outgoing_request_id": outgoing_request_id,
            "is_following": is_following,
        }

        # Real mutual connections (public, active, verified, unblocked)
        viewer_conn_ids = {
            row.user_high_id if row.user_low_id == viewer_id else row.user_low_id
            for row in db.session.scalars(
                select(Connection).where(
                    or_(Connection.user_low_id == viewer_id, Connection.user_high_id == viewer_id)
                )
            ).all()
        }
        target_conn_ids = {
            row.user_high_id if row.user_low_id == target_id else row.user_low_id
            for row in db.session.scalars(
                select(Connection).where(
                    or_(Connection.user_low_id == target_id, Connection.user_high_id == target_id)
                )
            ).all()
        }
        shared_ids = viewer_conn_ids & target_conn_ids
        if shared_ids:
            blocked_by_viewer = exists(
                select(UserBlock.id).where(
                    or_(
                        and_(
                            UserBlock.blocker_id == viewer_id,
                            UserBlock.blocked_id == ProfessionalProfile.user_id,
                        ),
                        and_(
                            UserBlock.blocker_id == ProfessionalProfile.user_id,
                            UserBlock.blocked_id == viewer_id,
                        ),
                    )
                )
            )
            mutual_query = (
                select(ProfessionalProfile)
                .join(User, ProfessionalProfile.user_id == User.id)
                .where(
                    ProfessionalProfile.user_id.in_(shared_ids),
                    ProfessionalProfile.visibility == "public",
                    User.account_active.is_(True),
                    User.email_verified_at.is_not(None),
                    User.suspended_at.is_(None),
                    not_(blocked_by_viewer),
                )
            )
            mutual_count = db.session.scalar(
                select(func.count()).select_from(mutual_query.subquery())
            ) or 0
            for item in db.session.scalars(mutual_query.order_by(User.full_name.asc()).limit(3)).all():
                mutual_connections.append(
                    {
                        "id": item.user_id,
                        "full_name": item.user.full_name,
                        "headline": item.headline,
                        "profile_url": url_for("profiles.public_profile", user_id=item.user_id),
                        "profile_photo_url": _photo_url_for(item),
                    }
                )

    # Suggested / similar professionals (real public, active, verified, unblocked)
    suggested_professionals = []
    exclude_ids = {target_id}
    if viewer_id is not None:
        exclude_ids.add(viewer_id)

    sim_query = (
        select(ProfessionalProfile)
        .join(User, ProfessionalProfile.user_id == User.id)
        .where(
            ProfessionalProfile.visibility == "public",
            not_(ProfessionalProfile.user_id.in_(exclude_ids)),
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        )
    )
    if viewer_id is not None:
        blocked_exists = exists(
            select(UserBlock.id).where(
                or_(
                    and_(
                        UserBlock.blocker_id == viewer_id,
                        UserBlock.blocked_id == ProfessionalProfile.user_id,
                    ),
                    and_(
                        UserBlock.blocker_id == ProfessionalProfile.user_id,
                        UserBlock.blocked_id == viewer_id,
                    ),
                )
            )
        )
        sim_query = sim_query.where(not_(blocked_exists))
        if owner:
            connected_exists = exists(
                select(Connection.id).where(
                    or_(
                        and_(
                            Connection.user_low_id == viewer_id,
                            Connection.user_high_id == ProfessionalProfile.user_id,
                        ),
                        and_(
                            Connection.user_low_id == ProfessionalProfile.user_id,
                            Connection.user_high_id == viewer_id,
                        ),
                    )
                )
            )
            pending_exists = exists(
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
            sim_query = sim_query.where(not_(connected_exists), not_(pending_exists))

    order_clauses = []
    if profile.show_skills or owner:
        owner_skill_ids = [item.skill_id for item in profile.skills]
        if owner_skill_ids:
            shares_skill = exists(
                select(ProfileSkill.id).where(
                    ProfileSkill.profile_id == ProfessionalProfile.id,
                    ProfileSkill.skill_id.in_(owner_skill_ids),
                )
            )
            order_clauses.append(case((shares_skill, 0), else_=1))
    if profile.industry_id is not None:
        order_clauses.append(
            case((ProfessionalProfile.industry_id == profile.industry_id, 0), else_=1)
        )
    if (profile.show_location or owner) and profile.region_id is not None:
        order_clauses.append(
            case((ProfessionalProfile.region_id == profile.region_id, 0), else_=1)
        )
    order_clauses.extend([ProfessionalProfile.updated_at.desc(), ProfessionalProfile.id.desc()])
    for item in db.session.scalars(sim_query.order_by(*order_clauses).limit(3)).all():
        suggested_professionals.append(
            {
                "id": item.user_id,
                "full_name": item.user.full_name,
                "headline": item.headline,
                "profile_url": url_for("profiles.public_profile", user_id=item.user_id),
                "profile_photo_url": _photo_url_for(item),
            }
        )

    # Relevant public organizations (only shown when non-empty; never exposes private orgs)
    relevant_organizations = []
    if not owner:
        org_query = select(Organization).where(Organization.visibility == "public")
        org_order = []
        if profile.industry_id is not None:
            org_order.append(
                case((Organization.industry_id == profile.industry_id, 0), else_=1)
            )
        if profile.show_location and profile.region_id is not None:
            org_order.append(
                case((Organization.region_id == profile.region_id, 0), else_=1)
            )
        org_order.extend([Organization.updated_at.desc(), Organization.name.asc()])
        relevant_organizations = db.session.scalars(
            org_query.order_by(*org_order).limit(3)
        ).all()

    return {
        "connection_count": connection_count,
        "relationship": relationship,
        "mutual_connections": mutual_connections,
        "mutual_count": mutual_count,
        "suggested_professionals": suggested_professionals,
        "relevant_organizations": relevant_organizations,
    }


def _record_form(section):
    return {
        "employment": EmploymentForm,
        "education": EducationForm,
        "certifications": CertificationForm,
        "projects": ProjectForm,
        "languages": LanguageForm,
    }[section]


def _save_record_payload(user, section, payload, record_id=None):
    if section == "languages":
        if hasattr(payload, "name"):
            name = payload.name.data
            proficiency = payload.proficiency.data
        else:
            name = payload.get("name")
            proficiency = payload.get("proficiency")
        return add_language(user, name, proficiency)
    save = {
        "employment": save_employment,
        "education": save_education,
        "certifications": save_certification,
        "projects": save_project,
    }[section]
    values = payload.data.copy() if hasattr(payload, "data") else payload
    if section == "employment" and hasattr(payload, "data") and values.get("currently_working"):
        values["end_date"] = None
    return save(user, values, record_id)


def _section_records(profile, section):
    return {
        "employment": profile.employment_history,
        "education": profile.education_history,
        "certifications": profile.certifications,
        "projects": profile.projects,
        "languages": profile.languages,
    }[section]


def _owner_section(section):
    profile = get_owner_profile(current_user)
    form_class = _record_form(section)
    form = form_class()
    if form.validate_on_submit():
        try:
            _save_record_payload(current_user, section, form)
        except ProfileError as error:
            field = None
            if section == "projects":
                field = {
                    "INVALID_DATES": form.end_date,
                    "INVALID_URL": form.project_url,
                }.get(error.code)
            elif section == "languages":
                field = {
                    "DUPLICATE_LANGUAGE": form.name,
                    "INVALID_PROFICIENCY": form.proficiency,
                }.get(error.code)
            if field is not None:
                field.errors.append(str(error))
            else:
                flash(str(error), "danger")
        else:
            flash("Your profile information has been saved.", "success")
            return redirect(url_for(f"profiles.manage_{section}"))
    return render_template(
        f"profiles/{section}.html",
        profile=profile,
        records=_section_records(profile, section),
        form=form,
        section=section,
        completion=profile_completion(profile)
        if section in {"employment", "education", "certifications", "projects", "languages"}
        else None,
    )


def _edit_record(section, record_id):
    try:
        item = get_profile_record(current_user, section, record_id)
    except ProfileError:
        abort(404)
    profile = (
        get_owner_profile(current_user)
        if section in {"employment", "education", "certifications", "projects", "languages"}
        else None
    )
    form = _record_form(section)(obj=item)
    if hasattr(form, "record_id"):
        form.record_id.data = str(record_id)
    if section == "languages" and request.method == "GET":
        form.name.data = item.language.name
    if form.validate_on_submit():
        try:
            if section == "languages":
                update_language(current_user, record_id, form.name.data, form.proficiency.data)
            else:
                _save_record_payload(current_user, section, form, record_id)
        except ProfileError as error:
            field = None
            if section == "projects":
                field = {
                    "INVALID_DATES": form.end_date,
                    "INVALID_URL": form.project_url,
                }.get(error.code)
            elif section == "languages" and error.code == "DUPLICATE_LANGUAGE":
                field = form.name
            if field is not None:
                field.errors.append(str(error))
            else:
                flash(str(error), "danger")
        else:
            flash("Your profile information has been updated.", "success")
            return redirect(url_for(f"profiles.manage_{section}"))
    template = {
        "education": "profiles/education_edit.html",
        "certifications": "profiles/certification_edit.html",
        "projects": "profiles/project_edit.html",
        "languages": "profiles/language_edit.html",
    }.get(section, "profiles/section_edit.html")
    return render_template(
        template,
        form=form,
        section=section,
        record_id=record_id,
        completion=profile_completion(profile) if profile is not None else None,
    )


@profiles_bp.get("/profiles/me")
@login_required
def my_profile():
    profile = get_owner_profile(current_user)
    return render_template(
        "profiles/profile.html",
        profile=profile,
        data=_profile_payload(profile, owner=True),
        owner=True,
        completion=profile_completion(profile),
        sidebar=_profile_page_context(profile, owner=True, viewer=current_user),
    )


@profiles_bp.route("/profiles/me/edit", methods=["GET", "POST"])
@login_required
def edit_profile():
    profile = get_owner_profile(current_user)
    form = ProfileEditForm(obj=profile) if request.method == "GET" else ProfileEditForm()
    form.region_code.choices = [("", "Select a region")] + [
        (region.code, region.name) for region in list_regions()
    ]
    if request.method == "GET":
        form.region_code.data = profile.region.code if profile.region else ""
        form.district_name.data = profile.district.name if profile.district else ""
        form.locality_name.data = profile.locality.name if profile.locality else ""
        form.industry_name.data = profile.industry.name if profile.industry else ""
        form.interests.data = ", ".join(
            item.interest.name for item in profile.interests
        )
        form.employment_preferences.data = [
            item.preference for item in profile.employment_preferences
        ]
    if form.validate_on_submit():
        raw_interests = form.interests.data if isinstance(form.interests.data, str) else ""
        payload = {
            "headline": form.headline.data,
            "about": form.about.data,
            "phone_number": form.phone_number.data,
            "country_code": form.country_code.data,
            "region_code": form.region_code.data,
            "district_name": form.district_name.data,
            "locality_name": form.locality_name.data,
            "industry_name": form.industry_name.data,
            "interests": [
                interest.strip()
                for interest in raw_interests.split(",")
                if interest.strip()
            ],
            "availability": form.availability.data,
            "employment_preferences": form.employment_preferences.data,
            "visibility": form.visibility.data,
            "show_location": form.show_location.data,
            "show_phone_number": form.show_phone_number.data,
            "show_skills": form.show_skills.data,
            "show_employment": form.show_employment.data,
            "show_education": form.show_education.data,
            "show_certifications": form.show_certifications.data,
            "show_projects": form.show_projects.data,
        }
        try:
            profile = update_profile(current_user, payload)
            for slot, image in (
                ("profile", form.profile_photo.data),
                ("cover", form.cover_photo.data),
            ):
                if image and getattr(image, "filename", ""):
                    profile = upload_profile_image(current_user, slot, image)
        except ProfileError as error:
            flash(str(error), "danger")
        else:
            flash("Your professional profile has been updated.", "success")
            return redirect(url_for("profiles.my_profile"))
    return render_template(
        "profiles/edit_profile.html",
        form=form,
        profile=profile,
        completion=profile_completion(profile),
    )


@profiles_bp.get("/professionals/<int:user_id>")
def public_profile(user_id):
    is_owner = current_user.is_authenticated and current_user.id == user_id
    if not is_owner and current_user.is_authenticated and is_blocked_between(current_user.id, user_id):
        abort(404)
    profile = get_public_profile(user_id)
    if profile is None:
        if is_owner:
            profile = get_owner_profile(current_user)
        else:
            abort(404)
    return render_template(
        "profiles/profile.html",
        profile=profile,
        data=_profile_payload(profile, owner=is_owner),
        owner=is_owner,
        completion=profile_completion(profile) if is_owner else None,
        sidebar=_profile_page_context(profile, owner=is_owner, viewer=current_user),
    )


@profiles_bp.route("/profiles/me/skills", methods=["GET", "POST"])
@login_required
def manage_skills():
    profile = get_owner_profile(current_user)
    form = SkillForm()
    if form.validate_on_submit():
        try:
            add_skill(
                current_user,
                form.name.data,
                form.proficiency.data,
                form.years_experience.data,
                form.category.data,
                form.featured.data,
            )
        except ProfileError as error:
            flash(str(error), "danger")
        else:
            flash("Skill added to your profile.", "success")
            return redirect(url_for("profiles.manage_skills"))
    return render_template(
        "profiles/skills.html",
        profile=profile,
        form=form,
        completion=profile_completion(profile),
    )


@profiles_bp.post("/profiles/me/skills/<int:association_id>/delete")
@login_required
def delete_skill(association_id):
    try:
        remove_skill(current_user, association_id)
    except ProfileError as error:
        flash(str(error), "danger")
    else:
        flash("Skill removed from your profile.", "success")
    return redirect(url_for("profiles.manage_skills"))


@profiles_bp.post("/profiles/me/media/<slot>/delete")
@login_required
def delete_profile_media(slot):
    try:
        delete_owned_media(current_user, slot)
    except ProfileError as error:
        flash(str(error), "danger")
    else:
        flash("Profile image removed.", "success")
    return redirect(url_for("profiles.edit_profile"))


for _section in ("employment", "education", "certifications", "projects", "languages"):
    def _view(section=_section):
        return _owner_section(section)

    profiles_bp.add_url_rule(
        f"/profiles/me/{_section}",
        endpoint=f"manage_{_section}",
        view_func=login_required(_view),
        methods=["GET", "POST"],
    )
    profiles_bp.add_url_rule(
        f"/profiles/me/{_section}/<int:record_id>/edit",
        endpoint=f"edit_{_section}",
        view_func=login_required(
            lambda record_id, section=_section: _edit_record(section, record_id)
        ),
        methods=["GET", "POST"],
    )


@profiles_bp.post("/profiles/me/<section>/<int:record_id>/delete")
@login_required
def delete_record(section, record_id):
    try:
        if section == "skills":
            remove_skill(current_user, record_id)
        else:
            delete_profile_record(current_user, section, record_id)
    except ProfileError as error:
        flash(str(error), "danger")
    else:
        flash("Profile information removed.", "success")
    endpoint = "profiles.manage_skills" if section == "skills" else f"profiles.manage_{section}"
    if section not in {"skills", "employment", "education", "certifications", "projects", "languages"}:
        abort(404)
    return redirect(url_for(endpoint))


@profiles_bp.get("/profile-media/<int:user_id>/<slot>/<filename>")
def profile_media(user_id, slot, filename):
    if slot not in {"profile", "cover"}:
        abort(404)
    profile = db.session.scalar(
        db.select(ProfessionalProfile).where(ProfessionalProfile.user_id == user_id)
    )
    if profile is None:
        abort(404)
    is_owner = current_user.is_authenticated and current_user.id == user_id
    if not is_owner:
        if current_user.is_authenticated and is_blocked_between(current_user.id, user_id):
            abort(404)
        profile = get_public_profile(user_id)
        if profile is None:
            abort(404)
    key = media_key_for_profile(profile, slot, filename)
    if key is None:
        abort(404)
    try:
        media_file = open_profile_image(key)
    except OSError:
        current_app.logger.exception("Could not read profile media")
        abort(404)
    response = send_file(media_file, mimetype="image/jpeg", conditional=True)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@profiles_bp.get("/api/v1/profiles/regions")
def api_regions():
    return jsonify(regions=[{"code": item.code, "name": item.name} for item in list_regions()])


@profiles_bp.get("/api/v1/profiles/regions/<region_code>/districts")
def api_districts(region_code):
    return jsonify(
        districts=[
            {"id": item.id, "name": item.name}
            for item in list_districts(region_code)
        ]
    )


@profiles_bp.get("/api/v1/profiles/districts/<int:district_id>/localities")
def api_localities(district_id):
    return jsonify(
        localities=[
            {"id": item.id, "name": item.name}
            for item in list_localities(district_id)
        ]
    )


@profiles_bp.get("/api/v1/profiles/me")
@login_required
def api_my_profile():
    profile = get_owner_profile(current_user)
    return jsonify(profile=_profile_payload(profile, owner=True))


@profiles_bp.route("/api/v1/profiles/me", methods=["PUT", "PATCH"])
@login_required
def api_update_my_profile():
    body = _json_body()
    if body is None:
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400
    try:
        profile = update_profile(current_user, body)
    except ProfileError as error:
        return _api_error(error)
    return jsonify(profile=_profile_payload(profile, owner=True))


@profiles_bp.get("/api/v1/profiles/<int:user_id>")
def api_public_profile(user_id):
    is_owner = current_user.is_authenticated and current_user.id == user_id
    if not is_owner and current_user.is_authenticated and is_blocked_between(current_user.id, user_id):
        return jsonify(error={"code": "PROFILE_NOT_FOUND", "message": "Profile not found."}), 404
    profile = get_public_profile(user_id)
    if profile is None and is_owner:
        profile = get_owner_profile(current_user)
    if profile is None:
        return jsonify(error={"code": "PROFILE_NOT_FOUND", "message": "Profile not found."}), 404
    return jsonify(profile=_profile_payload(profile, owner=is_owner))


@profiles_bp.post("/api/v1/profiles/me/skills")
@login_required
def api_add_skill():
    body = _json_body()
    if body is None:
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400
    try:
        add_skill(
            current_user,
            body.get("name"),
            body.get("proficiency"),
            body.get("years_experience"),
            body.get("category"),
            body.get("featured", False),
        )
    except ProfileError as error:
        return _api_error(error)
    return jsonify(profile=_profile_payload(get_owner_profile(current_user), owner=True)), 201


@profiles_bp.delete("/api/v1/profiles/me/skills/<int:association_id>")
@login_required
def api_delete_skill(association_id):
    try:
        remove_skill(current_user, association_id)
    except ProfileError as error:
        return _api_error(error)
    return jsonify(status="deleted"), 200


@profiles_bp.route("/api/v1/profiles/me/<section>", methods=["POST"])
@login_required
def api_add_record(section):
    body = _json_body()
    if body is None:
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400
    if section not in {"employment", "education", "certifications", "projects", "languages"}:
        return jsonify(error={"code": "UNKNOWN_SECTION", "message": "Unknown profile section."}), 404
    try:
        _save_record_payload(current_user, section, body)
    except ProfileError as error:
        return _api_error(error)
    return jsonify(profile=_profile_payload(get_owner_profile(current_user), owner=True)), 201


@profiles_bp.route(
    "/api/v1/profiles/me/<section>/<int:record_id>",
    methods=["PUT", "PATCH"],
)
@login_required
def api_update_record(section, record_id):
    body = _json_body()
    if body is None:
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400
    if section not in {"employment", "education", "certifications", "projects", "languages"}:
        return jsonify(error={"code": "UNKNOWN_SECTION", "message": "Unknown profile section."}), 404
    try:
        if section == "languages":
            update_language(
                current_user,
                record_id,
                body.get("name"),
                body.get("proficiency"),
            )
        else:
            _save_record_payload(current_user, section, body, record_id)
    except ProfileError as error:
        return _api_error(error)
    return jsonify(profile=_profile_payload(get_owner_profile(current_user), owner=True))


@profiles_bp.delete("/api/v1/profiles/me/<section>/<int:record_id>")
@login_required
def api_delete_record(section, record_id):
    try:
        delete_profile_record(current_user, section, record_id)
    except ProfileError as error:
        return _api_error(error)
    return jsonify(status="deleted"), 200
