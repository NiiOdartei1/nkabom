from sqlalchemy import func, select

from app.extensions import db
from app.models.networking import Connection
from app.models.recruitment import JobApplication, SavedJob


def _count_in_window(model, timestamp_column, window):
    return db.session.scalar(
        select(func.count())
        .select_from(model)
        .where(
            timestamp_column >= window.start_at,
            timestamp_column < window.end_at,
        )
    ) or 0


def aggregate_platform_outcomes(window):
    return {
        "window": {
            "start_date": window.start_date.isoformat(),
            "end_date": window.end_date.isoformat(),
        },
        "attributed_to_recommendations": False,
        "successful_connections": _count_in_window(
            Connection,
            Connection.created_at,
            window,
        ),
        "saved_jobs": _count_in_window(
            SavedJob,
            SavedJob.created_at,
            window,
        ),
        "applications_submitted": _count_in_window(
            JobApplication,
            JobApplication.submitted_at,
            window,
        ),
    }

