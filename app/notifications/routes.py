from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.notifications import notifications_bp
from app.services.notification_service import (
    DEFAULT_PREFERENCES,
    get_notification_preferences,
    list_notifications,
    mark_all_notifications_read,
    mark_notification_read,
    notification_summary,
    unread_notification_count,
    update_notification_preferences,
)


def _pagination():
    try:
        page = max(1, int(request.args.get("page", "1")))
        per_page = min(50, max(1, int(request.args.get("per_page", "20"))))
    except (TypeError, ValueError):
        return None
    return page, per_page


@notifications_bp.get("/notifications")
@login_required
def index():
    pagination = _pagination()
    if pagination is None:
        abort(400)
    notifications = list_notifications(current_user, *pagination)
    notification_items = []
    for notification in notifications.items:
        item = notification_summary(notification, current_user)
        item["display_time"] = (
            notification.created_at.strftime("%d %b %Y | %H:%M")
            if notification.created_at
            else ""
        )
        notification_items.append(item)
    return render_template(
        "notifications/index.html",
        notifications=notifications,
        unread_count=unread_notification_count(current_user),
        notification_items=notification_items,
    )


@notifications_bp.post("/notifications/<int:notification_id>/read")
@login_required
def mark_read(notification_id):
    if not mark_notification_read(current_user, notification_id):
        abort(404)
    flash("Notification marked as read.", "success")
    target = request.form.get("next", "")
    if (
        not target.startswith("/")
        or target.startswith("//")
        or "\\" in target
    ):
        target = url_for("notifications.index")
    return redirect(target)


@notifications_bp.post("/notifications/read-all")
@login_required
def mark_all_read():
    mark_all_notifications_read(current_user)
    flash("All notifications marked as read.", "success")
    return redirect(url_for("notifications.index"))


@notifications_bp.route("/notifications/preferences", methods=["GET", "POST"])
@login_required
def preferences():
    preferences = get_notification_preferences(current_user)
    if request.method == "POST":
        updates = {}
        submitted_categories = {}
        validation_error = False
        for category in DEFAULT_PREFERENCES:
            in_app_key = f"{category}_in_app"
            email_key = f"{category}_email"
            in_app_values = request.form.getlist(in_app_key)
            email_values = request.form.getlist(email_key)
            in_app_enabled = bool(in_app_values)
            email_enabled = (
                bool(email_values)
                if preferences["email_available"]
                else preferences["categories"][category]["email"]
            )
            if in_app_values and in_app_values != ["on"]:
                validation_error = True
            if (
                preferences["email_available"]
                and email_values
                and email_values != ["on"]
            ):
                validation_error = True
            submitted_categories[category] = {
                "in_app": in_app_enabled,
                "email": email_enabled,
            }
            updates[category] = {"in_app": in_app_enabled}
            if preferences["email_available"]:
                updates[category]["email"] = email_enabled

        if validation_error:
            flash("Invalid preference selection. Please use the provided controls.", "danger")
            preferences = {
                **preferences,
                "categories": submitted_categories,
            }
        else:
            try:
                update_notification_preferences(current_user, updates)
            except ValueError as error:
                flash(str(error), "danger")
                preferences = {
                    **preferences,
                    "categories": submitted_categories,
                }
            else:
                flash("Notification preferences saved.", "success")
                return redirect(url_for("notifications.preferences"))
    return render_template(
        "notifications/preferences.html",
        preferences=preferences,
        categories=DEFAULT_PREFERENCES,
    )


@notifications_bp.get("/api/v1/notifications")
@login_required
def api_index():
    pagination = _pagination()
    if pagination is None:
        return jsonify(error={"code": "INVALID_PAGINATION", "message": "Invalid page values."}), 400
    unread_only = request.args.get("unread_only", "").casefold() in {"1", "true", "yes"}
    notifications = list_notifications(current_user, *pagination, unread_only=unread_only)
    return jsonify(
        notifications=[
            notification_summary(item, current_user)
            for item in notifications.items
        ],
        pagination={"page": notifications.page, "pages": notifications.pages, "total": notifications.total},
        unread_count=unread_notification_count(current_user),
    )


@notifications_bp.post("/api/v1/notifications/<int:notification_id>/read")
@login_required
def api_mark_read(notification_id):
    if not mark_notification_read(current_user, notification_id):
        return jsonify(error={"code": "NOTIFICATION_NOT_FOUND", "message": "Notification not found."}), 404
    return jsonify(status="read"), 200


@notifications_bp.post("/api/v1/notifications/read-all")
@login_required
def api_mark_all_read():
    mark_all_notifications_read(current_user)
    return jsonify(status="read", unread_count=0), 200


@notifications_bp.get("/api/v1/notifications/unread-count")
@login_required
def api_unread_count():
    return jsonify(unread_count=unread_notification_count(current_user))


@notifications_bp.get("/api/v1/notifications/preferences")
@login_required
def api_preferences():
    return jsonify(preferences=get_notification_preferences(current_user))


@notifications_bp.put("/api/v1/notifications/preferences")
@login_required
def api_update_preferences():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400
    try:
        updated = update_notification_preferences(
            current_user,
            body.get("categories", body),
        )
    except ValueError as error:
        return jsonify(error={"code": "INVALID_PREFERENCES", "message": str(error)}), 400
    return jsonify(preferences=updated), 200
