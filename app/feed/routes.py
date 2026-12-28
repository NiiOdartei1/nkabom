from datetime import date

from flask import (
    abort,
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
from app.feed import feed_bp
from app.feed.forms import CommentForm, PostForm, ReportForm
from app.models.identity import User
from app.models.networking import Connection, ConnectionRequest, UserBlock
from app.models.organizations import Organization
from app.models.professional import ProfessionalProfile
from app.models.recruitment import Job
from app.network.services import user_summary
from app.profiles.services import profile_completion
from app.services.notification_service import (
    list_notifications,
    notification_summary,
    unread_notification_count,
)
from app.feed.services import (
    FeedError,
    add_comment,
    add_reaction,
    create_post,
    delete_comment,
    delete_post,
    get_owned_post,
    get_viewable_post,
    list_comments,
    list_feed,
    list_reports,
    moderation_report_json,
    post_media_file,
    remove_reaction,
    remove_repost,
    report_post,
    report_user,
    repost_post,
    resolve_report,
    serialize_comment,
    serialize_post,
    update_comment,
    update_post,
)


def _api_error(error):
    return jsonify(error={"code": error.code, "message": str(error)}), error.status_code


def _payload():
    body = request.get_json(silent=True)
    if isinstance(body, dict):
        return body
    return request.form.to_dict()


def _pagination():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "20"))
    except (TypeError, ValueError):
        return None
    return (page, per_page) if page >= 1 and per_page >= 1 else None


def _viewer_id():
    return current_user.id if current_user.is_authenticated else None


def _safe_next(default):
    target = request.form.get("next", "")
    if (
        isinstance(target, str)
        and target.startswith("/")
        and not target.startswith("//")
        and "\\" not in target
    ):
        return redirect(target)
    return redirect(default)


def _feed_json(page):
    return jsonify(
        items=page.items,
        pagination={
            "page": page.page,
            "per_page": page.per_page,
            "pages": page.pages,
            "total": page.total,
            "has_next": page.has_next,
            "has_prev": page.has_prev,
        },
    )


def _format_profile_location(profile, *, force_show=False):
    if profile is None or (not force_show and not profile.show_location):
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


def _profile_photo_for(user_id, profile):
    if profile is None or not profile.profile_photo_key:
        return None
    filename = profile.profile_photo_key.rsplit("/", 1)[-1]
    return url_for(
        "profiles.profile_media",
        user_id=user_id,
        slot="profile",
        filename=filename,
    )


def _feed_sidebar_context(viewer):
    profile = db.session.scalar(
        select(ProfessionalProfile).where(ProfessionalProfile.user_id == viewer.id)
    )
    completion = profile_completion(profile) if profile is not None else None
    connection_count = db.session.scalar(
        select(func.count(Connection.id)).where(
            or_(Connection.user_low_id == viewer.id, Connection.user_high_id == viewer.id)
        )
    ) or 0
    pending_request_count = db.session.scalar(
        select(func.count(ConnectionRequest.id)).where(
            ConnectionRequest.recipient_id == viewer.id,
            ConnectionRequest.status == "pending",
        )
    ) or 0
    unread_notifications = unread_notification_count(viewer)
    recent_notifications = list_notifications(viewer, page=1, per_page=3)
    recent_activity = [
        notification_summary(item, viewer)
        for item in recent_notifications.items
    ]

    blocked_exists = exists(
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
    connected_exists = exists(
        select(Connection.id).where(
            or_(
                and_(
                    Connection.user_low_id == viewer.id,
                    Connection.user_high_id == ProfessionalProfile.user_id,
                ),
                and_(
                    Connection.user_low_id == ProfessionalProfile.user_id,
                    Connection.user_high_id == viewer.id,
                ),
            )
        )
    )
    pending_exists = exists(
        select(ConnectionRequest.id).where(
            ConnectionRequest.status == "pending",
            or_(
                and_(
                    ConnectionRequest.requester_id == viewer.id,
                    ConnectionRequest.recipient_id == ProfessionalProfile.user_id,
                ),
                and_(
                    ConnectionRequest.recipient_id == viewer.id,
                    ConnectionRequest.requester_id == ProfessionalProfile.user_id,
                ),
            ),
        )
    )
    suggested_query = (
        select(ProfessionalProfile)
        .join(User, ProfessionalProfile.user_id == User.id)
        .where(
            ProfessionalProfile.visibility == "public",
            ProfessionalProfile.user_id != viewer.id,
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
            not_(blocked_exists),
            not_(connected_exists),
            not_(pending_exists),
        )
    )
    order_clauses = []
    if profile is not None and profile.industry_id is not None:
        order_clauses.append(
            case((ProfessionalProfile.industry_id == profile.industry_id, 0), else_=1)
        )
    if profile is not None and profile.region_id is not None:
        order_clauses.append(
            case((ProfessionalProfile.region_id == profile.region_id, 0), else_=1)
        )
    order_clauses.extend([ProfessionalProfile.updated_at.desc(), ProfessionalProfile.id.desc()])
    suggested_profiles = db.session.scalars(
        suggested_query.order_by(*order_clauses).limit(4)
    ).all()
    suggested_professionals = []
    for item in suggested_profiles:
        summary = user_summary(item.user)
        summary["profile_photo_url"] = _profile_photo_for(item.user_id, item)
        summary["location"] = _format_profile_location(item)
        suggested_professionals.append(summary)

    today = date.today()
    job_query = (
        select(Job)
        .join(Organization, Job.organization_id == Organization.id)
        .where(
            Job.status == "published",
            Organization.visibility == "public",
            or_(Job.application_deadline.is_(None), Job.application_deadline >= today),
        )
    )
    job_order = []
    if profile is not None and profile.industry_id is not None:
        job_order.append(case((Job.industry_id == profile.industry_id, 0), else_=1))
    if profile is not None and profile.region_id is not None:
        job_order.append(case((Job.region_id == profile.region_id, 0), else_=1))
    job_order.extend([Job.created_at.desc(), Job.id.desc()])
    relevant_jobs = db.session.scalars(job_query.order_by(*job_order).limit(4)).all()

    discover_organizations = db.session.scalars(
        select(Organization)
        .where(Organization.visibility == "public")
        .order_by(Organization.updated_at.desc(), Organization.name.asc())
        .limit(3)
    ).all()

    return {
        "profile_photo_url": _profile_photo_for(viewer.id, profile),
        "headline": profile.headline if profile else None,
        "location": _format_profile_location(profile, force_show=True),
        "completion": completion,
        "connection_count": connection_count,
        "pending_request_count": pending_request_count,
        "unread_notifications": unread_notifications,
        "recent_activity": recent_activity,
        "suggested_professionals": suggested_professionals,
        "relevant_jobs": relevant_jobs,
        "discover_organizations": discover_organizations,
    }


@feed_bp.get("/feed")
def timeline():
    pagination = _pagination()
    if pagination is None:
        abort(400)
    page = list_feed(_viewer_id(), *pagination)
    sidebar = _feed_sidebar_context(current_user) if current_user.is_authenticated else None
    return render_template(
        "feed/index.html",
        feed=page,
        post_form=PostForm(),
        comment_form=CommentForm(),
        report_form=ReportForm(),
        sidebar=sidebar,
    )


@feed_bp.route("/feed/posts/new", methods=["GET", "POST"])
@login_required
def new_post():
    form = PostForm()
    if form.validate_on_submit():
        try:
            create_post(
                current_user,
                form.content.data,
                form.audience.data,
                form.media.data,
            )
        except FeedError as error:
            flash(str(error), "danger")
        else:
            flash("Your post was published.", "success")
            return redirect(url_for("feed.timeline"))
    return render_template("feed/post_form.html", form=form, title="Create a post")


@feed_bp.route("/feed/posts/<int:post_id>/edit", methods=["GET", "POST"])
@login_required
def edit_post(post_id):
    try:
        post = get_owned_post(current_user, post_id)
    except FeedError:
        abort(404)
    form = PostForm(obj=post)
    if form.validate_on_submit():
        try:
            update_post(
                current_user,
                post.id,
                form.content.data,
                form.audience.data,
                form.media.data,
            )
        except FeedError as error:
            flash(str(error), "danger")
        else:
            flash("Your post was updated.", "success")
            return redirect(url_for("feed.timeline"))
    return render_template(
        "feed/post_form.html",
        form=form,
        title="Edit post",
        post=post,
    )


@feed_bp.post("/feed/posts/<int:post_id>/delete")
@login_required
def html_delete_post(post_id):
    try:
        delete_post(current_user, post_id)
    except FeedError as error:
        flash(str(error), "danger")
    else:
        flash("Your post was removed.", "success")
    return redirect(url_for("feed.timeline"))


@feed_bp.post("/feed/posts/<int:post_id>/reactions/<reaction_type>")
@login_required
def html_react(post_id, reaction_type):
    try:
        add_reaction(current_user, post_id, reaction_type)
    except FeedError as error:
        flash(str(error), "danger")
    else:
        flash("Reaction added.", "success")
    return _safe_next(url_for("feed.timeline"))


@feed_bp.post("/feed/posts/<int:post_id>/reactions/<reaction_type>/remove")
@login_required
def html_remove_reaction(post_id, reaction_type):
    try:
        remove_reaction(current_user, post_id, reaction_type)
    except FeedError as error:
        flash(str(error), "danger")
    return _safe_next(url_for("feed.timeline"))


@feed_bp.post("/feed/posts/<int:post_id>/comments")
@login_required
def html_comment(post_id):
    form = CommentForm()
    if form.validate_on_submit():
        try:
            parent_id = int(form.parent_id.data) if form.parent_id.data else None
            add_comment(current_user, post_id, form.content.data, parent_id)
        except (FeedError, ValueError) as error:
            flash(str(error), "danger")
    else:
        flash("Enter a comment before submitting.", "danger")
    return _safe_next(url_for("feed.html_comments", post_id=post_id))


@feed_bp.get("/feed/posts/<int:post_id>/comments")
def html_comments(post_id):
    pagination = _pagination()
    if pagination is None:
        abort(400)
    parent_arg = request.args.get("parent_id")
    try:
        parent_id = int(parent_arg) if parent_arg else None
        post = get_viewable_post(post_id, _viewer_id())
        comments = list_comments(post_id, _viewer_id(), *pagination, parent_id=parent_id)
    except (FeedError, ValueError) as error:
        if isinstance(error, FeedError) and error.status_code != 404:
            abort(error.status_code)
        abort(404)
    return render_template(
        "feed/comments.html",
        post=serialize_post(post, _viewer_id()),
        comments=comments,
        parent_id=parent_id,
        form=CommentForm(),
    )


@feed_bp.post("/feed/posts/<int:post_id>/repost")
@login_required
def html_repost(post_id):
    try:
        repost_post(current_user, post_id, request.form.get("comment"))
    except FeedError as error:
        flash(str(error), "danger")
    else:
        flash("Post reposted.", "success")
    return _safe_next(url_for("feed.timeline"))


@feed_bp.post("/feed/posts/<int:post_id>/report")
@login_required
def html_report_post(post_id):
    form = ReportForm()
    if form.validate_on_submit():
        try:
            report_post(current_user, post_id, form.reason.data, form.details.data)
        except FeedError as error:
            flash(str(error), "danger")
        else:
            flash("Your report was submitted for review.", "success")
    else:
        flash("Select a valid report reason.", "danger")
    return _safe_next(url_for("feed.timeline"))


@feed_bp.post("/feed/users/<int:user_id>/report")
@login_required
def html_report_user(user_id):
    form = ReportForm()
    if form.validate_on_submit():
        try:
            report_user(current_user, user_id, form.reason.data, form.details.data)
        except FeedError as error:
            flash(str(error), "danger")
        else:
            flash("Your report was submitted for review.", "success")
    else:
        flash("Select a valid report reason.", "danger")
    return _safe_next(url_for("profiles.public_profile", user_id=user_id))


@feed_bp.get("/feed/media/<int:post_id>")
def post_media(post_id):
    try:
        media_file, content_type = post_media_file(post_id, _viewer_id())
    except FeedError:
        abort(404)
    response = send_file(media_file, mimetype=content_type, conditional=True)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, no-store"
    if content_type.startswith("video/"):
        response.headers["Content-Security-Policy"] = "default-src 'none'"
    return response


@feed_bp.get("/api/v1/feed")
@feed_bp.get("/api/v1/feed/timeline")
def api_timeline():
    pagination = _pagination()
    if pagination is None:
        return jsonify(error={"code": "INVALID_PAGINATION", "message": "Invalid page values."}), 400
    return _feed_json(list_feed(_viewer_id(), *pagination))


@feed_bp.post("/api/v1/feed/posts")
@login_required
def api_create_post():
    body = _payload()
    try:
        post = create_post(
            current_user,
            body.get("content"),
            body.get("audience", "public"),
            request.files.get("media"),
        )
    except FeedError as error:
        return _api_error(error)
    return jsonify(post=serialize_post(post, current_user.id)), 201


@feed_bp.get("/api/v1/feed/posts/<int:post_id>")
def api_get_post(post_id):
    try:
        post = get_viewable_post(post_id, _viewer_id())
    except FeedError as error:
        return _api_error(error)
    return jsonify(post=serialize_post(post, _viewer_id()))


@feed_bp.route("/api/v1/feed/posts/<int:post_id>", methods=["PUT", "PATCH"])
@login_required
def api_update_post(post_id):
    body = _payload()
    try:
        post = get_owned_post(current_user, post_id)
        updated = update_post(
            current_user,
            post_id,
            body.get("content", post.content),
            body.get("audience", post.audience),
            request.files.get("media"),
        )
    except FeedError as error:
        return _api_error(error)
    return jsonify(post=serialize_post(updated, current_user.id))


@feed_bp.delete("/api/v1/feed/posts/<int:post_id>")
@login_required
def api_delete_post(post_id):
    try:
        delete_post(current_user, post_id)
    except FeedError as error:
        return _api_error(error)
    return jsonify(status="deleted"), 200


@feed_bp.post("/api/v1/feed/posts/<int:post_id>/reactions")
@login_required
def api_react(post_id):
    body = _payload()
    try:
        reaction = add_reaction(current_user, post_id, body.get("reaction_type"))
    except FeedError as error:
        return _api_error(error)
    return jsonify(id=reaction.id, reaction_type=reaction.reaction_type), 201


@feed_bp.delete("/api/v1/feed/posts/<int:post_id>/reactions/<reaction_type>")
@login_required
def api_remove_reaction(post_id, reaction_type):
    try:
        remove_reaction(current_user, post_id, reaction_type)
    except FeedError as error:
        return _api_error(error)
    return jsonify(status="removed"), 200


@feed_bp.route("/api/v1/feed/posts/<int:post_id>/comments", methods=["GET", "POST"])
def api_comments(post_id):
    if request.method == "GET":
        pagination = _pagination()
        if pagination is None:
            return jsonify(error={"code": "INVALID_PAGINATION", "message": "Invalid page values."}), 400
        parent_id = request.args.get("parent_id")
        try:
            parent_id = int(parent_id) if parent_id else None
            comments = list_comments(
                post_id,
                _viewer_id(),
                *pagination,
                parent_id=parent_id,
            )
        except (FeedError, ValueError) as error:
            if isinstance(error, FeedError):
                return _api_error(error)
            return jsonify(error={"code": "INVALID_PARENT", "message": "Invalid parent comment."}), 400
        return jsonify(
            comments=[serialize_comment(item) for item in comments.items],
            pagination={"page": comments.page, "pages": comments.pages, "total": comments.total},
        )
    if not current_user.is_authenticated:
        return jsonify(error={"code": "AUTHENTICATION_REQUIRED", "message": "Sign in to comment."}), 401
    body = _payload()
    try:
        parent_id = body.get("parent_id")
        parent_id = int(parent_id) if parent_id not in (None, "") else None
        comment = add_comment(current_user, post_id, body.get("content"), parent_id)
    except (FeedError, ValueError) as error:
        if isinstance(error, FeedError):
            return _api_error(error)
        return jsonify(error={"code": "INVALID_PARENT", "message": "Invalid parent comment."}), 400
    return jsonify(comment=serialize_comment(comment)), 201


@feed_bp.route("/api/v1/feed/comments/<int:comment_id>", methods=["PUT", "PATCH"])
@login_required
def api_update_comment(comment_id):
    body = _payload()
    try:
        comment = update_comment(current_user, comment_id, body.get("content"))
    except FeedError as error:
        return _api_error(error)
    return jsonify(comment=serialize_comment(comment))


@feed_bp.delete("/api/v1/feed/comments/<int:comment_id>")
@login_required
def api_delete_comment(comment_id):
    try:
        delete_comment(current_user, comment_id)
    except FeedError as error:
        return _api_error(error)
    return jsonify(status="deleted"), 200


@feed_bp.post("/api/v1/feed/posts/<int:post_id>/reposts")
@login_required
def api_repost(post_id):
    body = _payload()
    try:
        repost = repost_post(current_user, post_id, body.get("comment"))
    except FeedError as error:
        return _api_error(error)
    return jsonify(id=repost.id, original_post_id=repost.original_post_id), 201


@feed_bp.delete("/api/v1/feed/posts/<int:post_id>/reposts")
@login_required
def api_remove_repost(post_id):
    try:
        remove_repost(current_user, post_id)
    except FeedError as error:
        return _api_error(error)
    return jsonify(status="removed"), 200


@feed_bp.post("/api/v1/feed/posts/<int:post_id>/reports")
@login_required
def api_report_post(post_id):
    body = _payload()
    try:
        report = report_post(current_user, post_id, body.get("reason"), body.get("details"))
    except FeedError as error:
        return _api_error(error)
    return jsonify(report=moderation_report_json(report)), 201


@feed_bp.post("/api/v1/feed/users/<int:user_id>/reports")
@login_required
def api_report_user(user_id):
    body = _payload()
    try:
        report = report_user(current_user, user_id, body.get("reason"), body.get("details"))
    except FeedError as error:
        return _api_error(error)
    return jsonify(report=moderation_report_json(report)), 201


@feed_bp.get("/api/v1/feed/moderation/reports")
@login_required
def api_moderation_reports():
    pagination = _pagination()
    if pagination is None:
        return jsonify(error={"code": "INVALID_PAGINATION", "message": "Invalid page values."}), 400
    try:
        reports = list_reports(
            current_user,
            status=request.args.get("status"),
            page=pagination[0],
            per_page=pagination[1],
        )
    except FeedError as error:
        return _api_error(error)
    return jsonify(
        reports=[moderation_report_json(item) for item in reports.items],
        pagination={"page": reports.page, "pages": reports.pages, "total": reports.total},
    )


@feed_bp.patch("/api/v1/feed/moderation/reports/<int:report_id>")
@login_required
def api_resolve_report(report_id):
    body = _payload()
    try:
        report = resolve_report(
            current_user,
            report_id,
            body.get("status"),
            body.get("note"),
        )
    except FeedError as error:
        return _api_error(error)
    return jsonify(report=moderation_report_json(report))
