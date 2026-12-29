from datetime import date, datetime, time, timedelta, timezone
from functools import wraps

from email_validator import EmailNotValidError, validate_email
from flask import (
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import case, func, select
from sqlalchemy.exc import SQLAlchemyError

from app.admin import admin_bp
from app.admin.services import get_admin_dashboard_overview
from app.admin.user_management import (
    AccountManagementError,
    change_account_suspension,
    get_managed_account_detail,
    get_user_management_overview,
    list_managed_accounts,
)
from app.auth.forms import LoginForm
from app.auth.services import (
    AuthError,
    authenticate_administrator,
    email_verification_policy_payload,
    record_logout,
    set_email_verification_policy,
)
from app.extensions import db
from app.models.email_infrastructure import EmailInfrastructureSettings, EmailOutbox
from app.models.email_verification import EmailVerificationPolicy
from app.models.identity import Administrator
from app.services.email_infrastructure import (
    email_infrastructure_payload,
    email_interface_enabled,
    set_email_delivery_enabled,
    set_email_interface_enabled,
    update_email_settings,
)
from app.services.email_service import (
    email_delivery_is_available,
    email_retry_is_available,
    retry_email_outbox,
    send_email,
)
from app.feed.services import FeedError, list_reports, resolve_report
from app.recommendations.engagement_services import (
    EngagementError,
    get_platform_engagement,
    parse_analytics_window,
)
from app.recommendations.core import IntelligenceError, api_error_payload
from app.recommendations.engine_registry import (
    get_engine_registry,
    update_engine_setting,
)
from app.recommendations.evaluation import aggregate_platform_outcomes
from app.services.activity_service import RateLimitExceeded, consume_rate_limit


def _is_admin_account(user):
    return isinstance(user, Administrator) and user.role in {"admin", "superadmin"}


def _safe_admin_next(candidate):
    return (
        isinstance(candidate, str)
        and candidate.startswith("/admin/")
        and not candidate.startswith("//")
        and "\\" not in candidate
    )


def _admin_login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(
                url_for("admin.login", next=request.full_path.rstrip("?"))
            )
        return view(*args, **kwargs)

    return wrapped


def _superadmin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        administrator = current_user if _is_admin_account(current_user) else None
        if (
            administrator is None
            or administrator.role != "superadmin"
        ):
            if request.path.startswith("/api/"):
                return jsonify(
                    error={
                        "code": "SUPERADMIN_REQUIRED",
                        "message": "SuperAdmin access is required.",
                    }
                ), 403
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def _admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not _is_admin_account(current_user):
            if request.path.startswith("/api/"):
                return jsonify(
                    error={
                        "code": "ADMIN_REQUIRED",
                        "message": "Administrator access is required.",
                    }
                ), 403
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def _email_feature_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not email_interface_enabled():
            abort(404)
        return view(*args, **kwargs)

    return wrapped


def _api_settings_response(status=200):
    return jsonify(settings=email_infrastructure_payload()), status


def _system_setting_checkbox(field):
    unexpected = set(request.form.keys()) - {"csrf_token", field}
    if unexpected:
        raise ValueError("Unsupported system setting field.")
    values = request.form.getlist(field)
    if not values:
        return False
    if len(values) != 1 or values[0] != "on":
        raise ValueError("Enter a valid value for this setting.")
    return True


@admin_bp.route("/admin/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated and _is_admin_account(current_user):
        return redirect(url_for("admin.dashboard"))

    form = LoginForm()
    if form.validate_on_submit():
        try:
            administrator = authenticate_administrator(
                form.email.data,
                form.password.data,
            )
        except AuthError as error:
            if error.status_code == 429:
                flash("Too many sign-in attempts. Please try again later.", "warning")
                return render_template("admin/login.html", form=form), 429
            flash(
                "Administrator credentials were not accepted.",
                "danger",
            )
        else:
            login_user(administrator, remember=form.remember.data, fresh=True)
            candidate = request.args.get("next", "")
            return redirect(
                candidate
                if _safe_admin_next(candidate)
                else url_for("admin.dashboard")
            )
    return render_template("admin/login.html", form=form)


@admin_bp.post("/admin/logout")
@_admin_login_required
def logout():
    record_logout(current_user)
    logout_user()
    flash("You have been signed out of the admin portal.", "success")
    if request.form.get("destination") == "public":
        return redirect(url_for("public.index"))
    return redirect(url_for("admin.login"))


def _validated_recipient(value):
    if not isinstance(value, str):
        raise ValueError("Enter a valid test recipient email address.")
    try:
        return validate_email(value.strip(), check_deliverability=False).normalized
    except EmailNotValidError as error:
        raise ValueError("Enter a valid test recipient email address.") from error


def _email_delivery_test(recipient):
    if not email_delivery_is_available():
        return None, (
            jsonify(
                error={
                    "code": "EMAIL_DELIVERY_UNAVAILABLE",
                    "message": "Email delivery is not active; the test message was not sent.",
                }
            ),
            409,
        )
    result = send_email(
        recipient,
        "Nkabom email infrastructure test",
        "This is a test message from the Nkabom email infrastructure settings.",
    )
    if result.error_code:
        return result, (
            jsonify(
                error={
                    "code": "EMAIL_DELIVERY_FAILED",
                    "message": "The test message could not be delivered and remains queued.",
                }
            ),
            502,
        )
    return result, None


@admin_bp.get("/admin")
@_admin_login_required
@_admin_required
def admin_root():
    return redirect(url_for("admin.dashboard"))


def _user_management_return_params():
    params = {}
    search = request.args.get("search", "").strip()
    if search and len(search) <= 254:
        params["search"] = search
    status = request.args.get("status", "").strip()
    if status in {"active", "suspended", "inactive", "unverified"}:
        params["status"] = status
    verification = request.args.get("verification", "").strip()
    if verification in {
        "verified",
        "unverified",
        "not_required",
        "not_applicable",
    }:
        params["verification"] = verification
    account_type = request.args.get(
        "directory_account_type",
        request.args.get("account_type", "all"),
    )
    if account_type in {"all", "member", "administrator"}:
        if current_user.is_super_admin or account_type != "administrator":
            params["directory_account_type"] = account_type
    for key in ("start_date", "end_date"):
        value = request.args.get(key, "").strip()
        if value:
            try:
                parsed = date.fromisoformat(value)
            except ValueError:
                continue
            if key != "end_date" or parsed != date.max:
                params[key] = parsed.isoformat()
    if "start_date" in params and "end_date" in params:
        if params["start_date"] > params["end_date"]:
            params.pop("start_date")
            params.pop("end_date")
    page = request.args.get("page", "")
    if page.isdecimal():
        try:
            params["page"] = min(int(page), 1_000_000)
        except ValueError:
            pass
    return params


@admin_bp.get("/admin/dashboard")
@_admin_login_required
@_admin_required
def dashboard():
    overview = get_admin_dashboard_overview(current_user)
    for metric in overview["metrics"]:
        if metric["key"] == "pending-reports":
            metric["url"] = url_for("admin.moderation_reports")
    for activity in overview["recent_activity"]:
        if activity["category"] == "organization":
            activity["url"] = url_for(
                "companies.organization_profile",
                slug=activity["slug"],
            )
        elif activity["category"] == "job":
            activity["url"] = url_for("jobs.detail", job_id=activity["job_id"])
        elif activity["category"] == "report":
            activity["url"] = url_for(
                "admin.moderation_reports",
                status=activity["status"],
            )
    return render_template(
        "admin/dashboard/index.html",
        overview=overview,
        is_superadmin=current_user.is_super_admin,
        email_feature_enabled=email_interface_enabled(),
    )


@admin_bp.get("/admin/engagement")
@_admin_login_required
@_admin_required
def engagement_dashboard():
    try:
        window = parse_analytics_window(
            request.args.get("start_date"),
            request.args.get("end_date"),
        )
    except EngagementError as error:
        abort(error.status_code, description=str(error))
    try:
        consume_rate_limit(
            current_user,
            "engagement_analytics",
            current_app.config.get("RATE_LIMIT_ENGAGEMENT_ANALYTICS", 60),
            60,
        )
    except RateLimitExceeded as error:
        abort(429, description=str(error))
    analytics = get_platform_engagement(window)
    return render_template(
        "admin/dashboard/engagement.html",
        analytics=analytics,
        is_superadmin=current_user.is_super_admin,
    )


@admin_bp.get("/api/v1/admin/engagement")
@_admin_login_required
@_admin_required
def api_engagement_dashboard():
    try:
        window = parse_analytics_window(
            request.args.get("start_date"),
            request.args.get("end_date"),
        )
    except EngagementError as error:
        return jsonify(error={"code": error.code, "message": str(error)}), error.status_code
    try:
        consume_rate_limit(
            current_user,
            "engagement_analytics",
            current_app.config.get("RATE_LIMIT_ENGAGEMENT_ANALYTICS", 60),
            60,
        )
    except RateLimitExceeded as error:
        return jsonify(error={"code": "RATE_LIMITED", "message": str(error)}), 429
    return jsonify(analytics=get_platform_engagement(window))


@admin_bp.get("/admin/intelligence")
@_admin_login_required
@_admin_required
def intelligence_dashboard():
    try:
        window = parse_analytics_window(
            request.args.get("start_date"),
            request.args.get("end_date"),
        )
    except EngagementError as error:
        abort(error.status_code, description=str(error))
    try:
        engines = get_engine_registry()
        outcomes = aggregate_platform_outcomes(window)
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error(
            "Unable to load unified intelligence data (%s).",
            type(error).__name__,
        )
        abort(503, description="Intelligence data is temporarily unavailable.")
    return render_template(
        "admin/dashboard/intelligence.html",
        engines=engines,
        outcomes=outcomes,
        can_manage_engines=current_user.is_super_admin,
    )


@admin_bp.get("/api/v1/admin/intelligence")
@_admin_login_required
@_admin_required
def api_intelligence_dashboard():
    try:
        window = parse_analytics_window(
            request.args.get("start_date"),
            request.args.get("end_date"),
        )
    except EngagementError as error:
        return jsonify(api_error_payload(error)), error.status_code
    try:
        engines = get_engine_registry()
        outcomes = aggregate_platform_outcomes(window)
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error(
            "Unable to load unified intelligence data (%s).",
            type(error).__name__,
        )
        return jsonify(
            error={
                "code": "INTELLIGENCE_UNAVAILABLE",
                "message": "Intelligence data is temporarily unavailable.",
            }
        ), 503
    return jsonify(
        engines=engines,
        outcomes=outcomes,
    )


def _update_engine_setting(engine_key, *, enabled, weights):
    setting = update_engine_setting(
        engine_key,
        enabled=enabled,
        weights=weights,
        updated_by=current_user,
    )
    db.session.commit()
    return setting


@admin_bp.post("/admin/intelligence/engines/<engine_key>")
@_admin_login_required
@_superadmin_required
def update_intelligence_engine(engine_key):
    enabled_values = request.form.getlist("enabled")
    enabled = "true" in enabled_values
    weights = {
        key[len("weight_"):]: value
        for key, value in request.form.items()
        if key.startswith("weight_")
    }
    for signal, value in weights.items():
        try:
            weights[signal] = float(value)
        except ValueError:
            pass
    try:
        _update_engine_setting(engine_key, enabled=enabled, weights=weights or None)
    except IntelligenceError as error:
        db.session.rollback()
        flash(str(error), "danger")
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error(
            "Unable to save recommendation engine settings (%s).",
            type(error).__name__,
        )
        flash(
            "Engine settings could not be saved because the database is temporarily unavailable.",
            "danger",
        )
    else:
        flash("Intelligence engine settings updated.", "success")
    return redirect(url_for("admin.intelligence_dashboard"))


@admin_bp.put("/api/v1/admin/intelligence/engines/<engine_key>")
@login_required
@_superadmin_required
def api_update_intelligence_engine(engine_key):
    payload = request.get_json(silent=True)
    if (
        not isinstance(payload, dict)
        or not payload
        or set(payload) - {"enabled", "weights"}
    ):
        return jsonify(
            error={
                "code": "INVALID_ENGINE_SETTING",
                "message": "Provide enabled and/or scoring weights.",
            }
        ), 400
    try:
        setting = _update_engine_setting(
            engine_key,
            enabled=payload.get("enabled"),
            weights=payload.get("weights"),
        )
    except IntelligenceError as error:
        db.session.rollback()
        return jsonify(api_error_payload(error)), error.status_code
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.error(
            "Unable to save recommendation engine settings (%s).",
            type(error).__name__,
        )
        return jsonify(
            error={
                "code": "INTELLIGENCE_UNAVAILABLE",
                "message": "Engine settings could not be saved because the database is temporarily unavailable.",
            }
        ), 503
    return jsonify(
        setting={
            "engine": setting.engine_key,
            "enabled": setting.enabled,
            "weights": setting.weights,
            "updated_at": setting.updated_at.isoformat()
            if setting.updated_at
            else None,
        }
    )


@admin_bp.get("/admin/users")
@_admin_login_required
@_admin_required
def user_management():
    summary = get_user_management_overview(current_user)
    search = request.args.get("search", "").strip()
    if len(search) > 254:
        abort(400, description="Search must be 254 characters or fewer.")
    status = request.args.get("status", "").strip()
    verification = request.args.get("verification", "").strip()
    account_type = request.args.get("account_type", "all").strip()
    start_date_value = request.args.get("start_date", "").strip()
    end_date_value = request.args.get("end_date", "").strip()
    try:
        start_date = date.fromisoformat(start_date_value) if start_date_value else None
        end_date = date.fromisoformat(end_date_value) if end_date_value else None
    except ValueError:
        abort(400, description="Enter valid registration dates.")
    if end_date == date.max:
        abort(400, description="The registration end date is outside the supported range.")
    raw_page = request.args.get("page", "1")
    if not raw_page.isdecimal():
        abort(400, description="Page must be a positive whole number.")
    try:
        page = min(int(raw_page), 1_000_000)
    except ValueError:
        abort(400, description="Page must be a positive whole number.")
    try:
        directory = list_managed_accounts(
            current_user,
            search=search,
            status=status,
            verification=verification,
            account_type=account_type,
            start_date=start_date,
            end_date=end_date,
            page=page,
        )
    except AccountManagementError as error:
        abort(error.status_code, description=str(error))

    filters = {
        key: value
        for key, value in {
            "search": search,
            "status": status,
            "verification": verification,
            "account_type": account_type,
            "start_date": start_date_value,
            "end_date": end_date_value,
        }.items()
        if value and not (key == "account_type" and value == "all")
    }
    for item in directory["items"]:
        detail_query = {
            key: value for key, value in filters.items() if key != "account_type"
        }
        detail_query["directory_account_type"] = account_type
        detail_query["page"] = directory["page"]
        item["detail_url"] = url_for(
            "admin.user_detail",
            account_type=item["account_type"],
            account_id=item["id"],
            **detail_query,
        )
    return render_template(
        "admin/users/index.html",
        summary=summary,
        directory=directory,
        filters=filters,
        search=search,
        status=status,
        verification=verification,
        account_type=account_type,
        start_date=start_date_value,
        end_date=end_date_value,
        is_superadmin=current_user.is_super_admin,
    )


@admin_bp.get("/admin/users/<account_type>/<int:account_id>")
@_admin_login_required
@_admin_required
def user_detail(account_type, account_id):
    try:
        detail = get_managed_account_detail(
            current_user,
            account_type,
            account_id,
        )
    except AccountManagementError as error:
        abort(error.status_code, description=str(error))
    return_params = _user_management_return_params()
    directory_params = dict(return_params)
    directory_params["account_type"] = directory_params.pop(
        "directory_account_type", "all"
    )
    return render_template(
        "admin/users/detail.html",
        detail=detail,
        account=detail["account"],
        return_params=return_params,
        return_url=url_for("admin.user_management", **directory_params),
        is_superadmin=current_user.is_super_admin,
    )


@admin_bp.post("/admin/users/<account_type>/<int:account_id>/<action>")
@_admin_login_required
@_admin_required
def update_user_account(account_type, account_id, action):
    if action not in {"suspend", "reactivate"}:
        abort(404)
    try:
        change_account_suspension(
            current_user,
            account_type,
            account_id,
            suspended=action == "suspend",
            reason=request.form.get("reason", ""),
        )
    except AccountManagementError as error:
        if error.status_code in {403, 404}:
            abort(error.status_code, description=str(error))
        flash(str(error), "danger")
    else:
        flash(
            "Account suspended and active sessions invalidated."
            if action == "suspend"
            else "Account reactivated. Existing sessions remain signed out.",
            "success",
        )
    return redirect(
        url_for(
            "admin.user_detail",
            account_type=account_type,
            account_id=account_id,
            **_user_management_return_params(),
        )
    )


@admin_bp.get("/admin/moderation/reports")
@_admin_login_required
@_admin_required
def moderation_reports():
    try:
        reports = list_reports(
            current_user,
            status=request.args.get("status"),
            page=int(request.args.get("page", "1")),
            per_page=int(request.args.get("per_page", "20")),
        )
    except (FeedError, ValueError) as error:
        if isinstance(error, FeedError) and error.status_code != 403:
            abort(error.status_code)
        abort(403)
    return render_template("admin/moderation/reports.html", reports=reports)


@admin_bp.post("/admin/moderation/reports/<int:report_id>")
@_admin_login_required
@_admin_required
def resolve_moderation_report(report_id):
    try:
        resolve_report(
            current_user,
            report_id,
            request.form.get("status"),
            request.form.get("note"),
        )
    except FeedError as error:
        flash(str(error), "danger")
    else:
        flash("Moderation decision recorded.", "success")
    return redirect(url_for("admin.moderation_reports"))


@admin_bp.get("/admin/system-settings")
@_admin_login_required
@_superadmin_required
def system_settings():
    return render_template(
        "admin/settings/system.html",
        email_feature_enabled=email_interface_enabled(),
        email_infrastructure=email_infrastructure_payload(),
        verification_policy=email_verification_policy_payload(),
        email_configuration_persisted=(
            db.session.get(EmailInfrastructureSettings, 1) is not None
        ),
        verification_policy_persisted=(
            db.session.get(EmailVerificationPolicy, 1) is not None
        ),
    )


@admin_bp.post("/admin/system-settings/email-feature")
@_admin_login_required
@_superadmin_required
def update_email_feature():
    try:
        enabled = _system_setting_checkbox("enabled")
        set_email_interface_enabled(current_user, enabled)
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "danger")
        return redirect(url_for("admin.system_settings"))
    flash(
        "Email infrastructure settings are now available."
        if enabled
        else "Email infrastructure settings are hidden and database-configured delivery is disabled.",
        "success",
    )
    return redirect(url_for("admin.system_settings"))


@admin_bp.post("/admin/system-settings/email-verification")
@_admin_login_required
@_superadmin_required
def update_email_verification_settings():
    try:
        required = _system_setting_checkbox("required")
        set_email_verification_policy(current_user, required)
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "danger")
    else:
        flash(
            "Email verification is now required for new accounts."
            if required
            else "Email verification is not required; existing accounts retain their verification state.",
            "success",
        )
    return redirect(url_for("admin.system_settings"))


@admin_bp.post("/admin/system-settings/email-delivery")
@_admin_login_required
@_superadmin_required
def update_email_delivery():
    try:
        enabled = _system_setting_checkbox("enabled")
        set_email_delivery_enabled(current_user, enabled)
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "danger")
    else:
        flash(
            "Email delivery is enabled."
            if enabled
            else "Email delivery is disabled.",
            "success",
        )
    return redirect(url_for("admin.system_settings"))


@admin_bp.get("/api/v1/admin/system-settings/email-verification")
@login_required
@_superadmin_required
def api_email_verification_settings():
    return jsonify(settings=email_verification_policy_payload()), 200


@admin_bp.put("/api/v1/admin/system-settings/email-verification")
@login_required
@_superadmin_required
def api_update_email_verification_settings():
    payload = request.get_json(silent=True)
    if (
        not isinstance(payload, dict)
        or set(payload) != {"required"}
        or not isinstance(payload.get("required"), bool)
    ):
        return jsonify(
            error={
                "code": "INVALID_EMAIL_VERIFICATION_POLICY",
                "message": "A boolean required value is required.",
            }
        ), 400
    try:
        settings = set_email_verification_policy(
            current_user,
            payload["required"],
        )
    except ValueError as error:
        db.session.rollback()
        return jsonify(
            error={
                "code": "INVALID_EMAIL_VERIFICATION_POLICY",
                "message": str(error),
            }
        ), 400
    return jsonify(settings=settings), 200


def _email_provider_status(database_settings):
    provider = current_app.extensions.get("email_provider")
    if database_settings is not None:
        provider_name = (
            "SMTP"
            if database_settings.provider_type == "smtp"
            else "Configured provider"
        )
        configuration_complete = bool(
            database_settings.smtp_host
            and database_settings.smtp_port
            and database_settings.sender_email
            and database_settings.sender_name
            and (
                not database_settings.smtp_username
                or database_settings.smtp_password_encrypted
            )
        )
    elif provider is not None:
        provider_name = "Application-provided service"
        configuration_complete = None
    elif current_app.config.get("SMTP_HOST"):
        provider_name = "SMTP (deployment-managed)"
        configuration_complete = bool(
            current_app.config.get("SMTP_HOST")
            and current_app.config.get("SMTP_PORT")
            and current_app.config.get("MAIL_FROM")
        )
    else:
        provider_name = "Not configured"
        configuration_complete = False

    return provider_name, configuration_complete


@admin_bp.get("/admin/system-settings/email")
@_email_feature_required
@_admin_login_required
@_superadmin_required
def email_infrastructure_settings():
    settings = email_infrastructure_payload()
    database_settings = db.session.get(EmailInfrastructureSettings, 1)
    outbox_last_success = db.session.scalar(
        select(EmailOutbox.sent_at)
        .where(EmailOutbox.status == "sent", EmailOutbox.sent_at.is_not(None))
        .order_by(EmailOutbox.sent_at.desc(), EmailOutbox.id.desc())
        .limit(1)
    )
    provider_name, configuration_complete = _email_provider_status(
        database_settings
    )

    return render_template(
        "admin/email_infrastructure/settings.html",
        settings=settings,
        verification_policy=email_verification_policy_payload(),
        delivery_available=email_delivery_is_available(),
        configuration_complete=configuration_complete,
        provider_name=provider_name,
        last_successful_delivery=outbox_last_success,
        form_values=None,
        form_error=None,
    )


@admin_bp.post("/admin/system-settings/email")
@_email_feature_required
@_admin_login_required
@_superadmin_required
def save_email_infrastructure_settings():
    safe_fields = {
        "smtp_host",
        "smtp_port",
        "smtp_username",
        "smtp_use_tls",
        "smtp_use_ssl",
        "sender_email",
        "sender_name",
        "delivery_enabled",
    }
    allowed_fields = safe_fields | {"smtp_password", "csrf_token"}
    form_values = {
        field: request.form.get(field, "")
        for field in safe_fields
        if field not in {"smtp_use_tls", "smtp_use_ssl", "delivery_enabled"}
    }
    for field in ("smtp_use_tls", "smtp_use_ssl", "delivery_enabled"):
        form_values[field] = request.form.getlist(field) == ["on"]

    try:
        if set(request.form.keys()) - allowed_fields:
            raise ValueError("The request contains unsupported email settings.")
        for field in ("smtp_use_tls", "smtp_use_ssl", "delivery_enabled"):
            values = request.form.getlist(field)
            if values and values != ["on"]:
                raise ValueError("Enter a valid value for each email setting.")
        raw_port = request.form.get("smtp_port", "587")
        if not raw_port.isdecimal():
            raise ValueError("SMTP port must be a whole number.")
        port = int(raw_port)
        payload = {
            "provider_type": "smtp",
            "smtp_host": form_values["smtp_host"],
            "smtp_port": port,
            "smtp_username": form_values["smtp_username"],
            "smtp_password": request.form.get("smtp_password", ""),
            "smtp_use_tls": form_values["smtp_use_tls"],
            "smtp_use_ssl": form_values["smtp_use_ssl"],
            "sender_email": form_values["sender_email"],
            "sender_name": form_values["sender_name"],
            "delivery_enabled": form_values["delivery_enabled"],
        }
        update_email_settings(current_user, payload)
    except (ValueError, TypeError) as error:
        db.session.rollback()
        settings = email_infrastructure_payload()
        database_settings = db.session.get(EmailInfrastructureSettings, 1)
        provider_name, configuration_complete = _email_provider_status(
            database_settings
        )
        return render_template(
            "admin/email_infrastructure/settings.html",
            settings=settings,
            verification_policy=email_verification_policy_payload(),
            delivery_available=email_delivery_is_available(),
            configuration_complete=configuration_complete,
            provider_name=provider_name,
            last_successful_delivery=db.session.scalar(
                select(EmailOutbox.sent_at)
                .where(
                    EmailOutbox.status == "sent",
                    EmailOutbox.sent_at.is_not(None),
                )
                .order_by(EmailOutbox.sent_at.desc(), EmailOutbox.id.desc())
                .limit(1)
            ),
            form_values=form_values,
            form_error=str(error),
        ), 400
    flash("Email infrastructure settings saved.", "success")
    return redirect(url_for("admin.email_infrastructure_settings"))


@admin_bp.post("/admin/system-settings/email/test")
@_email_feature_required
@_admin_login_required
@_superadmin_required
def test_email_infrastructure():
    try:
        recipient = _validated_recipient(request.form.get("recipient"))
        result, error_response = _email_delivery_test(recipient)
    except ValueError as error:
        flash(str(error), "danger")
        return redirect(url_for("admin.email_infrastructure_settings"))
    if error_response:
        flash(error_response[0].get_json()["error"]["message"], "warning")
    elif result.status == "sent":
        flash("The test email was delivered.", "success")
    else:
        flash("The test email was queued; delivery is not confirmed.", "info")
    return redirect(url_for("admin.email_infrastructure_settings"))


@admin_bp.get("/admin/system-settings/email/deliveries")
@_email_feature_required
@_admin_login_required
@_superadmin_required
def email_delivery_logs():
    supported_statuses = {"", "sent", "queued", "failed"}
    filter_errors = []
    status_filter = request.args.get("status", "").strip()
    recipient_search = request.args.get("recipient", "").strip()
    start_date_value = request.args.get("start_date", "").strip()
    end_date_value = request.args.get("end_date", "").strip()

    if status_filter not in supported_statuses:
        filter_errors.append("Choose a supported delivery status.")
    if len(recipient_search) > 254:
        filter_errors.append("Recipient search must be 254 characters or fewer.")

    start_date = None
    end_date = None
    if start_date_value:
        try:
            start_date = date.fromisoformat(start_date_value)
        except ValueError:
            filter_errors.append("Enter a valid start date.")
    if end_date_value:
        try:
            end_date = date.fromisoformat(end_date_value)
        except ValueError:
            filter_errors.append("Enter a valid end date.")
    if start_date and end_date and start_date > end_date:
        filter_errors.append("Start date must not be after end date.")
    if end_date == date.max:
        filter_errors.append("End date is outside the supported range.")

    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1

    filter_params = {}
    if status_filter in supported_statuses and status_filter:
        filter_params["status"] = status_filter
    if recipient_search and len(recipient_search) <= 254:
        filter_params["recipient"] = recipient_search
    if start_date:
        filter_params["start_date"] = start_date.isoformat()
    if end_date and end_date != date.max:
        filter_params["end_date"] = end_date.isoformat()

    active_filters = []
    filter_labels = {
        "sent": "Sent",
        "queued": "Queued",
        "failed": "Failed",
    }
    if "status" in filter_params:
        active_filters.append(
            {
                "label": f"Status: {filter_labels[status_filter]}",
                "remove_url": url_for(
                    "admin.email_delivery_logs",
                    **{key: value for key, value in filter_params.items() if key != "status"},
                ),
            }
        )
    if "recipient" in filter_params:
        active_filters.append(
            {
                "label": f"Recipient: {recipient_search}",
                "remove_url": url_for(
                    "admin.email_delivery_logs",
                    **{key: value for key, value in filter_params.items() if key != "recipient"},
                ),
            }
        )
    if "start_date" in filter_params:
        active_filters.append(
            {
                "label": f"From: {start_date.isoformat()}",
                "remove_url": url_for(
                    "admin.email_delivery_logs",
                    **{key: value for key, value in filter_params.items() if key != "start_date"},
                ),
            }
        )
    if "end_date" in filter_params:
        active_filters.append(
            {
                "label": f"Through: {end_date.isoformat()}",
                "remove_url": url_for(
                    "admin.email_delivery_logs",
                    **{key: value for key, value in filter_params.items() if key != "end_date"},
                ),
            }
        )

    delivery_query = select(EmailOutbox)
    if not filter_errors:
        if status_filter == "sent":
            delivery_query = delivery_query.where(EmailOutbox.status == "sent")
        elif status_filter == "queued":
            delivery_query = delivery_query.where(
                EmailOutbox.status == "queued",
                EmailOutbox.last_error_code.is_(None),
            )
        elif status_filter == "failed":
            delivery_query = delivery_query.where(
                EmailOutbox.status == "queued",
                EmailOutbox.last_error_code.is_not(None),
            )
        if recipient_search:
            delivery_query = delivery_query.where(
                EmailOutbox.recipient.startswith(
                    recipient_search.lower(),
                    autoescape=True,
                )
            )
        if start_date:
            delivery_query = delivery_query.where(
                EmailOutbox.created_at
                >= datetime.combine(start_date, time.min, tzinfo=timezone.utc)
            )
        if end_date:
            delivery_query = delivery_query.where(
                EmailOutbox.created_at
                < datetime.combine(
                    end_date + timedelta(days=1),
                    time.min,
                    tzinfo=timezone.utc,
                )
            )
        pagination = db.paginate(
            delivery_query.order_by(
                EmailOutbox.created_at.desc(),
                EmailOutbox.id.desc(),
            ),
            page=page,
            per_page=20,
            max_per_page=20,
            error_out=False,
        )
        deliveries = []
        for item in pagination.items:
            failed = item.status == "queued" and item.last_error_code is not None
            deliveries.append(
                {
                    "id": item.id,
                    "recipient": item.recipient,
                    "status_label": (
                        "Sent"
                        if item.status == "sent"
                        else "Failed · retry pending"
                        if failed
                        else "Queued"
                    ),
                    "status_class": (
                        "is-success"
                        if item.status == "sent"
                        else "is-error"
                        if failed
                        else "is-pending"
                    ),
                    "attempt_count": item.attempt_count,
                    "created_at": item.created_at,
                    "completed_at": item.sent_at,
                    "error_summary": (
                        "The provider did not confirm delivery. Review the email configuration before retrying."
                        if item.last_error_code == "DELIVERY_FAILED"
                        else "Delivery failed. Internal provider details are not shown."
                        if failed
                        else None
                    ),
                    "retryable": failed,
                }
            )
    else:
        pagination = None
        deliveries = []

    summary = db.session.execute(
        select(
            func.count(EmailOutbox.id),
            func.coalesce(
                func.sum(case((EmailOutbox.status == "sent", 1), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (EmailOutbox.status == "queued")
                            & EmailOutbox.last_error_code.is_(None),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (EmailOutbox.status == "queued")
                            & EmailOutbox.last_error_code.is_not(None),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
        ).select_from(EmailOutbox)
    ).one()
    total_deliveries, sent_deliveries, queued_deliveries, failed_deliveries = summary

    email_settings = email_infrastructure_payload()
    database_settings = db.session.get(EmailInfrastructureSettings, 1)
    provider_name, configuration_complete = _email_provider_status(
        database_settings
    )
    response = render_template(
        "admin/email_infrastructure/deliveries.html",
        pagination=pagination,
        deliveries=deliveries,
        total_deliveries=total_deliveries,
        sent_deliveries=sent_deliveries,
        queued_deliveries=queued_deliveries,
        failed_deliveries=failed_deliveries,
        delivery_enabled=email_settings["delivery_enabled"],
        delivery_available=email_delivery_is_available(),
        provider_name=provider_name,
        configuration_complete=configuration_complete,
        retry_available=email_retry_is_available(),
        filter_errors=filter_errors,
        filter_values={
            "status": status_filter if status_filter in supported_statuses else "",
            "recipient": recipient_search[:254],
            "start_date": start_date_value,
            "end_date": end_date_value,
        },
        filter_params=filter_params,
        active_filters=active_filters,
    )
    return (response, 400) if filter_errors else response


@admin_bp.post(
    "/admin/system-settings/email/deliveries/<int:outbox_id>/retry"
)
@_email_feature_required
@_admin_login_required
@_superadmin_required
def retry_email_delivery(outbox_id):
    result = retry_email_outbox(outbox_id, actor=current_user)
    if result is None:
        flash("This email is not available for retry.", "warning")
    elif result.error_code:
        flash("Delivery failed again; the message remains queued.", "warning")
    elif result.status == "sent":
        flash("The email was delivered successfully after retry.", "success")
    else:
        flash("Email retry was queued; delivery is not confirmed.", "info")

    return_filters = {}
    for key in ("status", "recipient", "start_date", "end_date"):
        value = request.form.get(key, "").strip()
        if value and len(value) <= 254:
            return_filters[key] = value
    try:
        return_page = max(1, int(request.form.get("page", "1")))
    except ValueError:
        return_page = 1
    if return_page > 1:
        return_filters["page"] = return_page
    return redirect(
        url_for("admin.email_delivery_logs", **return_filters)
    )


@admin_bp.get("/api/v1/admin/system-settings/email")
@_email_feature_required
@_admin_login_required
@_superadmin_required
def api_email_infrastructure_settings():
    return _api_settings_response()


@admin_bp.put("/api/v1/admin/system-settings/email")
@_email_feature_required
@login_required
@_superadmin_required
def api_update_email_infrastructure_settings():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(
            error={"code": "INVALID_JSON", "message": "A JSON object is required."}
        ), 400
    try:
        update_email_settings(current_user, payload)
    except ValueError as error:
        db.session.rollback()
        return jsonify(
            error={"code": "INVALID_EMAIL_SETTINGS", "message": str(error)}
        ), 400
    return _api_settings_response()


@admin_bp.post("/api/v1/admin/system-settings/email/test")
@_email_feature_required
@login_required
@_superadmin_required
def api_test_email_infrastructure():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(
            error={"code": "INVALID_JSON", "message": "A JSON object is required."}
        ), 400
    try:
        recipient = _validated_recipient(payload.get("recipient"))
        result, error_response = _email_delivery_test(recipient)
    except ValueError as error:
        return jsonify(
            error={"code": "INVALID_RECIPIENT", "message": str(error)}
        ), 400
    if error_response:
        return error_response
    return jsonify(
        status=result.status,
        message=(
            "Email delivery completed."
            if result.status == "sent"
            else "Email is queued; delivery has not been confirmed."
        ),
    ), 200 if result.status == "sent" else 202


@admin_bp.get("/api/v1/admin/system-settings/email/deliveries")
@_email_feature_required
@login_required
@_superadmin_required
def api_email_delivery_logs():
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1
    pagination = db.paginate(
        select(EmailOutbox).order_by(
            EmailOutbox.created_at.desc(),
            EmailOutbox.id.desc(),
        ),
        page=page,
        per_page=20,
        max_per_page=20,
        error_out=False,
    )
    return jsonify(
        items=[
            {
                "id": item.id,
                "recipient": item.recipient,
                "subject": item.subject,
                "status": item.status,
                "attempt_count": item.attempt_count,
                "last_error_code": item.last_error_code,
                "created_at": item.created_at.isoformat() if item.created_at else None,
                "sent_at": item.sent_at.isoformat() if item.sent_at else None,
            }
            for item in pagination.items
        ],
        page=pagination.page,
        pages=pagination.pages,
        total=pagination.total,
    ), 200


@admin_bp.post("/api/v1/admin/system-settings/email/deliveries/<int:outbox_id>/retry")
@_email_feature_required
@login_required
@_superadmin_required
def api_retry_email_delivery(outbox_id):
    result = retry_email_outbox(outbox_id, actor=current_user)
    if result is None:
        return jsonify(
            error={
                "code": "EMAIL_NOT_RETRYABLE",
                "message": "This email is not available for retry.",
            }
        ), 404
    return jsonify(status=result.status), 202