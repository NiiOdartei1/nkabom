from datetime import datetime, time, timedelta, timezone

from sqlalchemy import String, and_, case, func, literal, or_, select

from app.auth.services import get_user_email_verification_state, utc_now
from app.extensions import db
from app.models.email_verification import UserEmailVerificationState
from app.models.identity import Administrator, AuthAuditEvent, User
from app.models.organizations import Organization, OrganizationMembership
from app.models.security import ActivityAuditEvent


_PAGE_SIZE = 20
_AUDIT_LIMIT = 30
_ACCOUNT_ACTION_EVENTS = (
    "user_suspended",
    "user_reactivated",
    "administrator_suspended",
    "administrator_reactivated",
)
_ACCOUNT_STATUSES = {"active", "suspended", "inactive", "unverified"}
_VERIFICATION_STATUSES = {
    "verified",
    "unverified",
    "not_required",
    "not_applicable",
}
_ACCOUNT_TYPES = {"all", "member", "administrator"}


class AccountManagementError(ValueError):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


def _require_administrator(administrator):
    if (
        not isinstance(administrator, Administrator)
        or not administrator.is_active
        or not administrator.is_admin
    ):
        raise AccountManagementError(
            "Administrator access is required.", 403
        )


def _require_superadministrator(administrator):
    _require_administrator(administrator)
    if not administrator.is_super_admin:
        raise AccountManagementError(
            "SuperAdmin access is required to manage administrator accounts.", 403
        )


def _member_verification_status():
    return case(
        (
            or_(
                User.email_verified_at.is_not(None),
                UserEmailVerificationState.state == "VERIFIED",
            ),
            "verified",
        ),
        (UserEmailVerificationState.state == "NOT_REQUIRED", "not_required"),
        else_="unverified",
    )


def _member_account_status():
    return case(
        (User.suspended_at.is_not(None), "suspended"),
        (User.account_active.is_(False), "inactive"),
        (_member_verification_status() == "unverified", "unverified"),
        else_="active",
    )


def get_user_management_overview(administrator):
    _require_administrator(administrator)
    verification_state = func.coalesce(
        UserEmailVerificationState.state, "PENDING"
    )
    verified = or_(
        User.email_verified_at.is_not(None),
        verification_state.in_(("VERIFIED", "NOT_REQUIRED")),
    )
    now = datetime.now(timezone.utc)
    row = db.session.execute(
        select(
            func.count(User.id),
            func.coalesce(
                func.sum(
                    case(
                        (
                            and_(
                                User.account_active.is_(True),
                                User.suspended_at.is_(None),
                                verified,
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(case((User.suspended_at.is_not(None), 1), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(case((~verified, 1), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(case((User.created_at >= now - timedelta(days=30), 1), else_=0)),
                0,
            ),
        )
        .select_from(User)
        .outerjoin(
            UserEmailVerificationState,
            UserEmailVerificationState.user_id == User.id,
        )
    ).one()
    return {
        "total": int(row[0]),
        "active": int(row[1]),
        "suspended": int(row[2]),
        "unverified": int(row[3]),
        "new_30_days": int(row[4]),
        "period_days": 30,
    }


def _account_records(administrator, account_type):
    member_records = (
        select(
            literal("member", type_=String()).label("account_type"),
            User.id.label("id"),
            User.full_name.label("full_name"),
            User.email.label("email"),
            User.created_at.label("created_at"),
            User.suspended_at.label("suspended_at"),
            _member_account_status().label("status"),
            _member_verification_status().label("verification_status"),
            literal(None, type_=String()).label("role"),
        )
        .select_from(User)
        .outerjoin(
            UserEmailVerificationState,
            UserEmailVerificationState.user_id == User.id,
        )
    )
    if account_type == "member" or not administrator.is_super_admin:
        return member_records.subquery()
    if account_type == "administrator":
        return (
            select(
                literal("administrator", type_=String()).label("account_type"),
                Administrator.id.label("id"),
                Administrator.full_name.label("full_name"),
                Administrator.email.label("email"),
                Administrator.created_at.label("created_at"),
                Administrator.suspended_at.label("suspended_at"),
                case(
                    (Administrator.suspended_at.is_not(None), "suspended"),
                    (Administrator.account_active.is_(False), "inactive"),
                    else_="active",
                ).label("status"),
                literal("not_applicable", type_=String()).label(
                    "verification_status"
                ),
                Administrator.role.label("role"),
            )
            .select_from(Administrator)
            .subquery()
        )

    administrator_records = select(
        literal("administrator", type_=String()).label("account_type"),
        Administrator.id.label("id"),
        Administrator.full_name.label("full_name"),
        Administrator.email.label("email"),
        Administrator.created_at.label("created_at"),
        Administrator.suspended_at.label("suspended_at"),
        case(
            (Administrator.suspended_at.is_not(None), "suspended"),
            (Administrator.account_active.is_(False), "inactive"),
            else_="active",
        ).label("status"),
        literal("not_applicable", type_=String()).label("verification_status"),
        Administrator.role.label("role"),
    ).select_from(Administrator)
    return member_records.union_all(administrator_records).subquery()


def list_managed_accounts(
    administrator,
    *,
    search="",
    status="",
    verification="",
    account_type="all",
    start_date=None,
    end_date=None,
    page=1,
):
    _require_administrator(administrator)
    if account_type not in _ACCOUNT_TYPES:
        raise AccountManagementError("Choose a supported account type.")
    if account_type == "administrator":
        _require_superadministrator(administrator)
    if status and status not in _ACCOUNT_STATUSES:
        raise AccountManagementError("Choose a supported account status.")
    if verification and verification not in _VERIFICATION_STATUSES:
        raise AccountManagementError("Choose a supported verification status.")
    if verification == "not_applicable":
        _require_superadministrator(administrator)
    if (
        start_date is not None
        and end_date is not None
        and start_date > end_date
    ):
        raise AccountManagementError(
            "Registration start date must not be after the end date."
        )

    records = _account_records(administrator, account_type)
    statement = select(records)
    if account_type != "all":
        statement = statement.where(records.c.account_type == account_type)
    if search:
        escaped_search = (
            search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        pattern = f"%{escaped_search}%"
        statement = statement.where(
            or_(
                records.c.full_name.ilike(pattern, escape="\\"),
                records.c.email.ilike(pattern, escape="\\"),
            )
        )
    if status:
        statement = statement.where(records.c.status == status)
    if verification:
        statement = statement.where(
            records.c.verification_status == verification
        )
    if start_date is not None:
        statement = statement.where(
            records.c.created_at
            >= datetime.combine(start_date, time.min, tzinfo=timezone.utc)
        )
    if end_date is not None:
        statement = statement.where(
            records.c.created_at
            < datetime.combine(
                end_date + timedelta(days=1), time.min, tzinfo=timezone.utc
            )
        )

    total = db.session.scalar(
        select(func.count()).select_from(statement.subquery())
    )
    pages = max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE)
    page = min(max(1, page), pages)
    rows = db.session.execute(
        statement.order_by(
            records.c.created_at.desc(),
            records.c.account_type.asc(),
            records.c.id.desc(),
        )
        .limit(_PAGE_SIZE)
        .offset((page - 1) * _PAGE_SIZE)
    ).mappings()
    items = []
    for row in rows:
        item = dict(row)
        item["initials"] = "".join(
            part[0] for part in item["full_name"].split()[:2] if part
        ).upper()
        items.append(item)
    return {
        "items": items,
        "total": total,
        "page": page,
        "pages": pages,
        "per_page": _PAGE_SIZE,
    }


def _load_account(administrator, account_type, account_id, *, lock=False):
    _require_administrator(administrator)
    if account_type == "member":
        statement = select(User).where(User.id == account_id)
        if lock:
            statement = statement.with_for_update()
        account = db.session.scalar(statement)
        target_type = "user"
    elif account_type == "administrator":
        _require_superadministrator(administrator)
        statement = select(Administrator).where(Administrator.id == account_id)
        if lock:
            statement = statement.with_for_update()
        account = db.session.scalar(statement)
        target_type = "administrator"
    else:
        raise AccountManagementError("Account not found.", 404)
    if account is None:
        raise AccountManagementError("Account not found.", 404)
    return account, target_type


def get_managed_account_detail(administrator, account_type, account_id):
    account, target_type = _load_account(administrator, account_type, account_id)
    is_member = account_type == "member"
    status = (
        _member_account_status_for(account)
        if is_member
        else (
            "suspended"
            if account.suspended_at is not None
            else "active"
            if account.account_active
            else "inactive"
        )
    )
    verification_status = (
        get_user_email_verification_state(account).lower()
        if is_member
        else "not_applicable"
    )
    account_data = {
        "account_type": account_type,
        "id": account.id,
        "full_name": account.full_name,
        "email": account.email,
        "created_at": account.created_at,
        "suspended_at": account.suspended_at,
        "status": status,
        "verification_status": verification_status,
        "role": None if is_member else account.role,
        "is_self": not is_member and account.id == administrator.id,
        "can_suspend": account.suspended_at is None
        and account.account_active
        and (is_member or account.id != administrator.id),
        "can_reactivate": account.suspended_at is not None
        and account.account_active
        and (is_member or account.id != administrator.id),
    }
    auth_column = (
        AuthAuditEvent.user_id if is_member else AuthAuditEvent.administrator_id
    )
    auth_events = db.session.execute(
        select(AuthAuditEvent.event_type, AuthAuditEvent.occurred_at)
        .where(auth_column == account.id)
        .order_by(AuthAuditEvent.occurred_at.desc(), AuthAuditEvent.id.desc())
        .limit(_AUDIT_LIMIT)
    ).all()
    events = [
        {
            "category": "Authentication",
            "label": event_type.replace("_", " ").capitalize(),
            "occurred_at": occurred_at,
            "details": None,
            "actor_name": None,
        }
        for event_type, occurred_at in auth_events
    ]
    account_events = db.session.execute(
        select(
            ActivityAuditEvent.event_type,
            ActivityAuditEvent.details,
            ActivityAuditEvent.created_at,
            Administrator.full_name,
        )
        .outerjoin(
            Administrator,
            Administrator.id == ActivityAuditEvent.administrator_id,
        )
        .where(
            ActivityAuditEvent.target_type == target_type,
            ActivityAuditEvent.target_id == account.id,
            ActivityAuditEvent.event_type.in_(_ACCOUNT_ACTION_EVENTS),
        )
        .order_by(
            ActivityAuditEvent.created_at.desc(),
            ActivityAuditEvent.id.desc(),
        )
        .limit(_AUDIT_LIMIT)
    ).all()
    events.extend(
        {
            "category": "Account administration",
            "label": event_type.replace("_", " ").capitalize(),
            "occurred_at": created_at,
            "details": details or {},
            "actor_name": actor_name,
        }
        for event_type, details, created_at, actor_name in account_events
    )
    events.sort(key=lambda event: event["occurred_at"], reverse=True)

    memberships = []
    if is_member:
        memberships = [
            {
                "name": name,
                "slug": slug,
                "role": role,
                "active": active,
                "created_at": created_at,
            }
            for name, slug, role, active, created_at in db.session.execute(
                select(
                    Organization.name,
                    Organization.slug,
                    OrganizationMembership.role,
                    OrganizationMembership.active,
                    OrganizationMembership.created_at,
                )
                .join(
                    Organization,
                    Organization.id == OrganizationMembership.organization_id,
                )
                .where(OrganizationMembership.user_id == account.id)
                .order_by(
                    OrganizationMembership.created_at.desc(),
                    OrganizationMembership.id.desc(),
                )
                .limit(_AUDIT_LIMIT)
            )
        ]
    return {
        "account": account_data,
        "authentication_events": events[:_AUDIT_LIMIT],
        "memberships": memberships,
    }


def _member_account_status_for(account):
    if account.suspended_at is not None:
        return "suspended"
    if not account.account_active:
        return "inactive"
    if get_user_email_verification_state(account) == "PENDING":
        return "unverified"
    return "active"


def change_account_suspension(
    administrator,
    account_type,
    account_id,
    *,
    suspended,
    reason,
):
    _require_administrator(administrator)
    if account_type == "administrator":
        _require_superadministrator(administrator)
    if not isinstance(suspended, bool):
        raise AccountManagementError("Choose a valid account action.")
    if not isinstance(reason, str):
        raise AccountManagementError("Enter a reason for this account change.")
    reason = reason.strip()
    if len(reason) < 8 or len(reason) > 500:
        raise AccountManagementError(
            "Enter a reason between 8 and 500 characters."
        )

    active_superadmins = None
    if account_type == "administrator" and suspended:
        _require_superadministrator(administrator)
        active_superadmins = db.session.scalars(
            select(Administrator.id)
            .where(
                Administrator.role == "superadmin",
                Administrator.account_active.is_(True),
                Administrator.suspended_at.is_(None),
            )
            .order_by(Administrator.id)
            .with_for_update()
        ).all()
    account, target_type = _load_account(
        administrator, account_type, account_id, lock=True
    )
    if isinstance(account, Administrator) and account.id == administrator.id:
        raise AccountManagementError(
            "You cannot change your own administrator account.", 403
        )
    if suspended:
        if account.suspended_at is not None:
            raise AccountManagementError(
                "This account is already suspended.", 409
            )
        if not account.account_active:
            raise AccountManagementError(
                "This inactive account cannot be suspended from this page.", 409
            )
        if isinstance(account, Administrator) and account.is_super_admin:
            if active_superadmins is not None and len(active_superadmins) <= 1:
                raise AccountManagementError(
                    "The last active SuperAdmin cannot be suspended.", 409
                )
        account.suspended_at = utc_now()
        action = "suspended"
    else:
        if account.suspended_at is None or not account.account_active:
            raise AccountManagementError(
                "This account is not eligible for reactivation.", 409
            )
        account.suspended_at = None
        action = "reactivated"

    account.auth_version += 1
    account_label = "user" if isinstance(account, User) else "administrator"
    db.session.add(
        ActivityAuditEvent(
            administrator_id=administrator.id,
            event_type=f"{account_label}_{action}",
            target_type=target_type,
            target_id=account.id,
            details={"reason": reason},
        )
    )
    db.session.commit()
    return account
