from flask import Blueprint


admin_bp = Blueprint(
    "admin",
    __name__,
    template_folder="templates",
    static_folder="static",
    static_url_path="/admin/static",
)


@admin_bp.app_context_processor
def inject_admin_template_helpers():
    from app.services.email_infrastructure import email_interface_enabled

    return {"admin_email_feature_enabled": email_interface_enabled}

from app.admin import routes as _routes