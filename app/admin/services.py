from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.extensions import db
from app.feed.services import list_reports
from app.jobs.services import list_recent_public_job_publications
from app.models.identity import User
from app.models.organizations import Organization
from app.models.recruitment import Job, JobApplication


_DASHBOARD_ACTIVITY_LIMIT = 5
_DASHBOARD_FEED_LIMIT = 12
_RECENT_PERIOD_DAYS = 30


def _count_rows(model, condition=None):
    statement = select(func.count(model.id))
    if condition is not None:
        statement = statement.where(condition)
    return db.session.scalar(statement)


def get_admin_dashboard_overview(administrator):
    cutoff = datetime.now(timezone.utc) - timedelta(days=_RECENT_PERIOD_DAYS)

    submitted_reports = list_reports(
        administrator,
        status="submitted",
        page=1,
        per_page=_DASHBOARD_ACTIVITY_LIMIT,
        newest_first=True,
    )
    under_review_reports = list_reports(
        administrator,
        status="under_review",
        page=1,
        per_page=_DASHBOARD_ACTIVITY_LIMIT,
        newest_first=True,
    )

    registered_users = _count_rows(User)
    new_registrations = _count_rows(User, User.created_at >= cutoff)
    organizations = _count_rows(Organization)
    published_jobs = _count_rows(Job, Job.status == "published")
    applications = _count_rows(JobApplication)
    recent_applications = _count_rows(JobApplication, JobApplication.submitted_at >= cutoff)
    pending_reports = submitted_reports.total + under_review_reports.total

    activity = []
    for (created_at,) in db.session.execute(
        select(User.created_at)
        .order_by(User.created_at.desc(), User.id.desc())
        .limit(_DASHBOARD_ACTIVITY_LIMIT)
    ):
        activity.append(
            {
                "category": "registration",
                "label": "New account registered",
                "occurred_at": created_at,
            }
        )

    for name, slug, created_at in db.session.execute(
        select(Organization.name, Organization.slug, Organization.created_at)
        .where(Organization.visibility == "public")
        .order_by(Organization.created_at.desc(), Organization.id.desc())
        .limit(_DASHBOARD_ACTIVITY_LIMIT)
    ):
        activity.append(
            {
                "category": "organization",
                "label": "Organization created",
                "resource_label": name,
                "slug": slug,
                "occurred_at": created_at,
            }
        )

    for job_id, title, published_at in list_recent_public_job_publications(
        _DASHBOARD_ACTIVITY_LIMIT
    ):
        activity.append(
            {
                "category": "job",
                "label": "Job published",
                "resource_label": title,
                "job_id": job_id,
                "occurred_at": published_at,
            }
        )

    for report in submitted_reports.items + under_review_reports.items:
        activity.append(
            {
                "category": "report",
                "label": (
                    "Report submitted"
                    if report.status == "submitted"
                    else "Report under review"
                ),
                "resource_label": "Review moderation queue",
                "status": report.status,
                "occurred_at": report.created_at,
            }
        )

    activity.sort(
        key=lambda item: (
            item["occurred_at"],
            item["category"],
            item.get("resource_label", ""),
        ),
        reverse=True,
    )

    return {
        "metrics": [
            {
                "key": "registered-users",
                "label": "Registered users",
                "value": registered_users,
                "detail": f"{new_registrations} registered in the last 30 days",
            },
            {
                "key": "new-registrations",
                "label": "New registrations",
                "value": new_registrations,
                "detail": "Last 30 days",
            },
            {
                "key": "organizations",
                "label": "Organizations",
                "value": organizations,
                "detail": "All registered organizations",
            },
            {
                "key": "published-jobs",
                "label": "Published jobs",
                "value": published_jobs,
                "detail": "Currently published",
            },
            {
                "key": "applications",
                "label": "Applications",
                "value": applications,
                "detail": f"{recent_applications} submitted in the last 30 days",
            },
            {
                "key": "pending-reports",
                "label": "Pending reports",
                "value": pending_reports,
                "detail": "Submitted or under review",
            },
        ],
        "pending_report_count": pending_reports,
        "recent_application_count": recent_applications,
        "recent_activity": activity[:_DASHBOARD_FEED_LIMIT],
    }