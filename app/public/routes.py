from flask import current_app, redirect, render_template, send_from_directory, url_for
from flask_login import current_user

from app.public import public_bp


@public_bp.get("/favicon.ico")
def favicon():
    return send_from_directory(
        current_app.static_folder,
        "images/Nkabom Connection Icon.png",
        mimetype="image/png",
    )


@public_bp.get("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("feed.timeline"))
    return render_template("public/index.html")
