from flask import (
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user

from app.auth import auth_bp
from app.auth.forms import (
    EmailForm,
    LoginForm,
    RegistrationForm,
    ResetPasswordForm,
    TokenForm,
)
from app.auth.services import (
    AuthError,
    authenticate_user,
    issue_email_verification,
    record_auth_event,
    record_logout,
    register_user,
    request_password_reset,
    reset_password,
    verify_email_token,
)
from app.extensions import db
from app.models.identity import User
from app.services.email_service import send_email


def _api_error(error):
    return jsonify(error={"code": error.code, "message": str(error)}), error.status_code


def _json_body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _send_verification(user, token):
    link = f"{current_app.config['PUBLIC_BASE_URL'].rstrip('/')}{url_for('auth.verify_email', token=token)}"
    send_email(
        user.email,
        "Verify your Nkabom account",
        f"Verify your email address using this link:\n\n{link}\n\n"
        "This link expires in 24 hours and can only be used once.",
        user_id=user.id,
    )


def _send_password_reset(user, token):
    link = (
        f"{current_app.config['PUBLIC_BASE_URL'].rstrip('/')}"
        f"{url_for('auth.reset_password_page', token=token)}"
    )
    send_email(
        user.email,
        "Reset your Nkabom password",
        f"Reset your password using this link:\n\n{link}\n\n"
        "This link expires in 30 minutes and can only be used once. "
        "If you did not request this, ignore this message.",
        user_id=user.id,
    )


def _user_json(user):
    return {"id": user.id, "full_name": user.full_name, "email": user.email}


def _safe_next_url(candidate):
    return candidate.startswith("/") and not candidate.startswith("//") and "\\" not in candidate


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    form = RegistrationForm()
    if form.validate_on_submit():
        try:
            user, token = register_user(
                form.full_name.data,
                form.email.data,
                form.password.data,
            )
        except AuthError as error:
            flash(str(error), "danger")
        else:
            if token is not None:
                _send_verification(user, token)
                flash(
                    "Verification instructions are queued. Check your email when delivery is configured.",
                    "success",
                )
            else:
                flash(
                    "Your account is ready. You can sign in now; your email address "
                    "has not been marked as verified.",
                    "success",
                )
            return redirect(url_for("auth.login"))
    return render_template("auth/register.html", form=form)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    form = LoginForm()
    if form.validate_on_submit():
        try:
            user = authenticate_user(form.email.data, form.password.data)
        except AuthError as error:
            flash(str(error), "danger")
            if error.status_code == 429:
                return render_template("auth/login.html", form=form), 429
        else:
            login_user(user, remember=form.remember.data, fresh=True)
            candidate = request.args.get("next", "")
            return redirect(candidate if _safe_next_url(candidate) else url_for("feed.timeline"))
    return render_template("auth/login.html", form=form)


@auth_bp.post("/logout")
@login_required
def logout():
    record_logout(current_user)
    logout_user()
    flash("You have been signed out.", "success")
    return redirect(url_for("public.index"))


@auth_bp.route("/verify-email/<token>", methods=["GET", "POST"])
def verify_email(token):
    form = TokenForm(token=token)
    if form.validate_on_submit():
        try:
            verify_email_token(form.token.data)
        except AuthError as error:
            flash(str(error), "danger")
        else:
            flash("Your email is verified and your account is active. You can now sign in.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/verify_email.html", form=form)


@auth_bp.post("/resend-verification")
def resend_verification():
    form = EmailForm()
    if form.validate_on_submit():
        user = db.session.scalar(
            db.select(User).where(User.email == form.email.data.strip().casefold())
        )
        if user is not None and user.email_verified_at is None:
            token = issue_email_verification(user)
            if token is not None:
                _send_verification(user, token)
        flash(
            "If the account needs verification, a verification email will be sent.",
            "info",
        )
    else:
        flash("Enter a valid email address.", "danger")
    return redirect(url_for("auth.login"))


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    form = EmailForm()
    if form.validate_on_submit():
        result = request_password_reset(form.email.data)
        if result is not None:
            user, token = result
            _send_password_reset(user, token)
        flash(
            "If an active account matches that address, password reset instructions will be sent.",
            "info",
        )
        return redirect(url_for("auth.forgot_password"))
    return render_template("auth/forgot_password.html", form=form)


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password_page(token):
    form = ResetPasswordForm(token=token)
    if form.validate_on_submit():
        try:
            reset_password(form.token.data, form.password.data)
        except AuthError as error:
            flash(str(error), "danger")
        else:
            flash("Your password has been reset. Sign in with your new password.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset_password.html", form=form)


@auth_bp.post("/api/v1/auth/register")
def api_register():
    body = _json_body()
    if body is None:
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400
    try:
        user, token = register_user(
            body.get("full_name"),
            body.get("email"),
            body.get("password"),
        )
    except AuthError as error:
        return _api_error(error)

    if token is not None:
        _send_verification(user, token)
        return jsonify(
            user=_user_json(user),
            status="verification_required",
            email_delivery="queued",
        ), 201
    return jsonify(
        user=_user_json(user),
        status="registered",
        email_verification="not_required",
    ), 201


@auth_bp.get("/api/v1/auth/csrf")
def api_csrf_token():
    from flask_wtf.csrf import generate_csrf

    return jsonify(csrf_token=generate_csrf()), 200


@auth_bp.post("/api/v1/auth/login")
def api_login():
    body = _json_body()
    if body is None:
        return jsonify(error={"code": "INVALID_JSON", "message": "A JSON object is required."}), 400
    remember = body.get("remember", False)
    if not isinstance(remember, bool):
        return jsonify(
            error={"code": "INVALID_REMEMBER", "message": "remember must be a boolean."}
        ), 400
    try:
        user = authenticate_user(body.get("email"), body.get("password"))
    except AuthError as error:
        return _api_error(error)
    login_user(user, remember=remember, fresh=True)
    return jsonify(user=_user_json(user)), 200


@auth_bp.post("/api/v1/auth/logout")
def api_logout():
    if not current_user.is_authenticated:
        return jsonify(error={"code": "AUTHENTICATION_REQUIRED", "message": "Sign in first."}), 401
    record_logout(current_user)
    logout_user()
    return jsonify(status="signed_out"), 200


@auth_bp.post("/api/v1/auth/verify-email")
def api_verify_email():
    body = _json_body()
    if body is None or not isinstance(body.get("token"), str):
        return jsonify(error={"code": "INVALID_REQUEST", "message": "A token is required."}), 400
    try:
        user = verify_email_token(body["token"])
    except AuthError as error:
        return _api_error(error)
    return jsonify(user=_user_json(user), status="active"), 200


@auth_bp.post("/api/v1/auth/verification/resend")
def api_resend_verification():
    body = _json_body()
    if body is None or not isinstance(body.get("email"), str):
        return jsonify(error={"code": "INVALID_REQUEST", "message": "An email is required."}), 400
    user = db.session.scalar(
        db.select(User).where(User.email == body["email"].strip().casefold())
    )
    if user is not None and user.email_verified_at is None:
        token = issue_email_verification(user)
        if token is not None:
            _send_verification(user, token)
    return jsonify(
        status="accepted",
        message="If the account needs verification, an email will be sent.",
    ), 202


@auth_bp.post("/api/v1/auth/password-reset/request")
def api_request_password_reset():
    body = _json_body()
    if body is None or not isinstance(body.get("email"), str):
        return jsonify(error={"code": "INVALID_REQUEST", "message": "An email is required."}), 400
    result = request_password_reset(body["email"])
    if result is not None:
        user, token = result
        _send_password_reset(user, token)
    return jsonify(
        status="accepted",
        message="If an active account matches that address, instructions will be sent.",
    ), 202


@auth_bp.post("/api/v1/auth/password-reset/confirm")
def api_confirm_password_reset():
    body = _json_body()
    if (
        body is None
        or not isinstance(body.get("token"), str)
        or not isinstance(body.get("password"), str)
    ):
        return jsonify(
            error={
                "code": "INVALID_REQUEST",
                "message": "A token and new password are required.",
            }
        ), 400
    try:
        reset_password(body["token"], body["password"])
    except AuthError as error:
        return _api_error(error)
    return jsonify(status="password_reset"), 200