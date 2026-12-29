from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import case, func, literal, select, union_all

from app.extensions import db
from app.models.feed import Comment, ContentReport, ModerationAction, Post, PostReaction, Repost
from app.models.identity import User
from app.recommendations.core import (
    IntelligenceError,
    eligible_account_conditions,
    not_blocked_condition,
    validate_pagination,
)
from app.recommendations.observability import instrument_engine
from app.recommendations.engagement_scoring import (
    ENGAGEMENT_SCORE_CAPS,
    ENGAGEMENT_SCORE_WEIGHTS,
    OLDER_POST_MULTIPLIER,
)


MAX_ANALYTICS_DAYS = 365
MAX_PAGE_NUMBER = 1_000_000
MAX_PAGE_SIZE = 50
DEFAULT_PAGE_SIZE = 10
RECENT_WINDOW = timedelta(days=7)


class EngagementError(IntelligenceError):
    def __init__(self, code, message, status_code=400):
        super().__init__(code, message, status_code)


@dataclass(frozen=True)
class AnalyticsWindow:
    start_date: date
    end_date: date
    start_at: datetime
    end_at: datetime


@dataclass(frozen=True)
class EngagementPage:
    items: list[dict]
    page: int
    per_page: int
    total: int
    pages: int
    has_next: bool
    has_prev: bool


def parse_analytics_window(start_value=None, end_value=None, *, today=None):
    today = today or datetime.now(timezone.utc).date()
    try:
        end_date = date.fromisoformat(end_value) if end_value else today
        start_date = (
            date.fromisoformat(start_value)
            if start_value
            else end_date - timedelta(days=29)
        )
    except (TypeError, ValueError) as error:
        raise EngagementError(
            "INVALID_DATE_RANGE",
            "Start and end dates must use YYYY-MM-DD format.",
        ) from error
    if end_date > today:
        raise EngagementError("INVALID_DATE_RANGE", "End date cannot be in the future.")
    if start_date > end_date:
        raise EngagementError("INVALID_DATE_RANGE", "Start date must not follow end date.")
    if (end_date - start_date).days + 1 > MAX_ANALYTICS_DAYS:
        raise EngagementError(
            "INVALID_DATE_RANGE",
            f"Date ranges cannot exceed {MAX_ANALYTICS_DAYS} days.",
        )
    return AnalyticsWindow(
        start_date=start_date,
        end_date=end_date,
        start_at=datetime.combine(start_date, time.min, timezone.utc),
        end_at=datetime.combine(end_date + timedelta(days=1), time.min, timezone.utc),
    )


def validate_analytics_pagination(page_value=1, per_page_value=DEFAULT_PAGE_SIZE):
    try:
        return validate_pagination(
            page_value,
            per_page_value,
            max_page=MAX_PAGE_NUMBER,
            max_per_page=MAX_PAGE_SIZE,
            message=(
                f"Page must be from 1 to {MAX_PAGE_NUMBER} and page size "
                f"from 1 to {MAX_PAGE_SIZE}."
            ),
        )
    except IntelligenceError as error:
        raise EngagementError(error.code, str(error)) from error


def _published_post_scope(*, start_at=None, end_at, author_id=None):
    query = (
        select(Post.id)
        .join(User, User.id == Post.author_id)
        .where(
            Post.created_at < end_at,
            Post.deleted_at.is_(None),
            Post.moderation_state == "visible",
            *eligible_account_conditions(User),
        )
    )
    if start_at is not None:
        query = query.where(Post.created_at >= start_at)
    if author_id is not None:
        query = query.where(Post.author_id == author_id)
    return query


def _blocked_actor_condition(owner_id, actor_column):
    return not_blocked_condition(owner_id, actor_column)


def _interaction_events(post_scope, window, *, owner_id=None):
    eligible_actor = (
        *eligible_account_conditions(User),
    )
    reactions = select(
        PostReaction.post_id.label("post_id"),
        PostReaction.user_id.label("actor_id"),
        literal("reaction").label("event_type"),
        PostReaction.created_at.label("occurred_at"),
        Post.post_type.label("post_type"),
        Post.audience.label("audience"),
    ).join(Post, Post.id == PostReaction.post_id).join(
        User, User.id == PostReaction.user_id
    ).where(
        Post.id.in_(post_scope),
        Post.deleted_at.is_(None),
        Post.moderation_state == "visible",
        PostReaction.created_at >= window.start_at,
        PostReaction.created_at < window.end_at,
        PostReaction.user_id != Post.author_id,
        *eligible_actor,
    )
    comments = select(
        Comment.post_id.label("post_id"),
        Comment.author_id.label("actor_id"),
        literal("comment").label("event_type"),
        Comment.created_at.label("occurred_at"),
        Post.post_type.label("post_type"),
        Post.audience.label("audience"),
    ).join(Post, Post.id == Comment.post_id).join(
        User, User.id == Comment.author_id
    ).where(
        Post.id.in_(post_scope),
        Post.deleted_at.is_(None),
        Post.moderation_state == "visible",
        Comment.deleted_at.is_(None),
        Comment.created_at >= window.start_at,
        Comment.created_at < window.end_at,
        Comment.author_id != Post.author_id,
        *eligible_actor,
    )
    reposts = select(
        Repost.original_post_id.label("post_id"),
        Repost.user_id.label("actor_id"),
        literal("repost").label("event_type"),
        Repost.created_at.label("occurred_at"),
        Post.post_type.label("post_type"),
        Post.audience.label("audience"),
    ).join(Post, Post.id == Repost.original_post_id).join(
        User, User.id == Repost.user_id
    ).where(
        Post.id.in_(post_scope),
        Post.deleted_at.is_(None),
        Post.moderation_state == "visible",
        Repost.created_at >= window.start_at,
        Repost.created_at < window.end_at,
        Repost.user_id != Post.author_id,
        *eligible_actor,
    )
    if owner_id is not None:
        blocked_reaction = _blocked_actor_condition(owner_id, PostReaction.user_id)
        blocked_comment = _blocked_actor_condition(owner_id, Comment.author_id)
        blocked_repost = _blocked_actor_condition(owner_id, Repost.user_id)
        reactions = reactions.where(blocked_reaction)
        comments = comments.where(blocked_comment)
        reposts = reposts.where(blocked_repost)
    return union_all(reactions, comments, reposts).subquery()


def _event_totals(events):
    counts = {"reaction": 0, "comment": 0, "repost": 0}
    for event_type, count in db.session.execute(
        select(events.c.event_type, func.count())
        .group_by(events.c.event_type)
    ).all():
        counts[event_type] = count
    return counts


def _unique_participant_count(events):
    return db.session.scalar(
        select(func.count(func.distinct(events.c.actor_id)))
    ) or 0


def _trend_rows(events, window):
    rows = db.session.execute(
        select(
            func.date(events.c.occurred_at).label("event_date"),
            events.c.event_type,
            func.count().label("event_count"),
        )
        .group_by(func.date(events.c.occurred_at), events.c.event_type)
        .order_by(func.date(events.c.occurred_at), events.c.event_type)
    ).all()
    totals = {}
    for event_date, event_type, count in rows:
        key = event_date.isoformat() if hasattr(event_date, "isoformat") else str(event_date)
        totals.setdefault(key, {"reactions": 0, "comments": 0, "reposts": 0})
        totals[key][{"reaction": "reactions", "comment": "comments", "repost": "reposts"}[event_type]] = count

    daily = []
    current = window.start_date
    while current <= window.end_date:
        key = current.isoformat()
        values = totals.get(key, {"reactions": 0, "comments": 0, "reposts": 0})
        daily.append(
            {
                "date": key,
                **values,
                "total": sum(values.values()),
            }
        )
        current += timedelta(days=1)
    maximum = max((item["total"] for item in daily), default=0)
    for item in daily:
        item["bar_percent"] = (
            round(item["total"] / maximum * 100, 1)
            if maximum
            else 0
        )
        item["reaction_share"] = (
            round(item["reactions"] / item["total"] * 100, 1)
            if item["total"]
            else 0
        )
        item["comment_share"] = (
            round(item["comments"] / item["total"] * 100, 1)
            if item["total"]
            else 0
        )
        item["repost_share"] = (
            round(item["reposts"] / item["total"] * 100, 1)
            if item["total"]
            else 0
        )
    return daily


def _grouped_metrics(events, dimension):
    group_column = getattr(events.c, dimension)
    rows = db.session.execute(
        select(
            group_column,
            func.sum(case((events.c.event_type == "reaction", 1), else_=0)),
            func.sum(case((events.c.event_type == "comment", 1), else_=0)),
            func.sum(case((events.c.event_type == "repost", 1), else_=0)),
            func.count(func.distinct(events.c.actor_id)),
        )
        .group_by(group_column)
        .order_by(group_column)
    ).all()
    return [
        {
            dimension: key,
            "reactions": reactions or 0,
            "comments": comments or 0,
            "reposts": reposts or 0,
            "unique_engaged_professionals": unique_users or 0,
        }
        for key, reactions, comments, reposts, unique_users in rows
    ]


def _recent_window_metrics(events, window):
    recent_start = max(window.start_at, window.end_at - RECENT_WINDOW)
    previous_start = max(window.start_at, recent_start - RECENT_WINDOW)
    recent_count, previous_count = db.session.execute(
        select(
            func.sum(
                case(
                    (
                        (events.c.occurred_at >= recent_start)
                        & (events.c.occurred_at < window.end_at),
                        1,
                    ),
                    else_=0,
                )
            ),
            func.sum(
                case(
                    (
                        (events.c.occurred_at >= previous_start)
                        & (events.c.occurred_at < recent_start),
                        1,
                    ),
                    else_=0,
                )
            ),
        )
    ).one()
    return {
        "last_7_days_events": recent_count or 0,
        "preceding_7_days_events": previous_count or 0,
    }


def _per_post_metrics(events):
    return (
        select(
            events.c.post_id.label("post_id"),
            func.sum(case((events.c.event_type == "reaction", 1), else_=0)).label("reactions"),
            func.sum(case((events.c.event_type == "comment", 1), else_=0)).label("comments"),
            func.sum(case((events.c.event_type == "repost", 1), else_=0)).label("reposts"),
            func.count(func.distinct(events.c.actor_id)).label("unique_users"),
        )
        .group_by(events.c.post_id)
        .subquery()
    )


def _sql_engagement_score(metrics, *, is_recent):
    interaction_score = sum(
        ENGAGEMENT_SCORE_WEIGHTS[key]
        * case(
            (metrics[key] >= ENGAGEMENT_SCORE_CAPS[key], 1.0),
            else_=metrics[key] / ENGAGEMENT_SCORE_CAPS[key],
        )
        for key in ENGAGEMENT_SCORE_WEIGHTS
    )
    return interaction_score * case(
        (is_recent, 1.0),
        else_=OLDER_POST_MULTIPLIER,
    )


@instrument_engine("engagement_intelligence", count_results=False)
def get_professional_engagement(user, window, *, page=1, per_page=DEFAULT_PAGE_SIZE):
    if user is None or not user.is_active:
        raise EngagementError(
            "ACCOUNT_UNAVAILABLE",
            "An active professional account is required.",
            403,
        )
    page, per_page = validate_analytics_pagination(page, per_page)
    post_scope = _published_post_scope(
        author_id=user.id,
        start_at=window.start_at,
        end_at=window.end_at,
    )
    post_count = db.session.scalar(
        select(func.count()).select_from(post_scope.subquery())
    ) or 0
    events = _interaction_events(post_scope, window, owner_id=user.id)
    totals = _event_totals(events)
    unique_users = _unique_participant_count(events)
    daily = _trend_rows(events, window)
    by_post_type = _grouped_metrics(events, "post_type")
    by_audience = _grouped_metrics(events, "audience")
    recent = _recent_window_metrics(events, window)

    post_metrics = _per_post_metrics(events)
    reactions = func.coalesce(post_metrics.c.reactions, 0)
    comments = func.coalesce(post_metrics.c.comments, 0)
    reposts = func.coalesce(post_metrics.c.reposts, 0)
    unique = func.coalesce(post_metrics.c.unique_users, 0)
    score = _sql_engagement_score(
        {
            "reactions": reactions,
            "comments": comments,
            "reposts": reposts,
            "unique_users": unique,
        },
        is_recent=Post.created_at >= window.end_at - RECENT_WINDOW,
    )
    best_posts = db.session.execute(
        select(
            Post.id,
            Post.created_at,
            Post.post_type,
            Post.audience,
            reactions.label("reactions"),
            comments.label("comments"),
            reposts.label("reposts"),
            unique.label("unique_engaged_professionals"),
        )
        .outerjoin(post_metrics, post_metrics.c.post_id == Post.id)
        .where(Post.id.in_(post_scope))
        .order_by(score.desc(), Post.created_at.desc(), Post.id.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
    ).all()
    best_items = [
        {
            "id": post_id,
            "created_at": created_at.isoformat() if created_at else None,
            "post_type": post_type,
            "audience": audience,
            "reactions": reaction_count,
            "comments": comment_count,
            "reposts": repost_count,
            "unique_engaged_professionals": unique_count,
        }
        for (
            post_id,
            created_at,
            post_type,
            audience,
            reaction_count,
            comment_count,
            repost_count,
            unique_count,
        ) in best_posts
    ]
    pages = (post_count + per_page - 1) // per_page
    return {
        "window": {
            "start_date": window.start_date.isoformat(),
            "end_date": window.end_date.isoformat(),
        },
        "totals": {
            "published_posts": post_count,
            "reaction_events": totals["reaction"],
            "comment_events": totals["comment"],
            "repost_events": totals["repost"],
            "engagement_events": sum(totals.values()),
            "unique_engaged_professionals": unique_users,
        },
        "recent": recent,
        "trends": daily,
        "by_post_type": by_post_type,
        "by_audience": by_audience,
        "best_posts": EngagementPage(
            items=best_items,
            page=page,
            per_page=per_page,
            total=post_count,
            pages=pages,
            has_next=page < pages,
            has_prev=page > 1 and post_count > 0,
        ),
    }


@instrument_engine("engagement_intelligence", count_results=False)
def get_platform_engagement(window):
    all_posts = _published_post_scope(end_at=window.end_at)
    period_posts = _published_post_scope(
        start_at=window.start_at,
        end_at=window.end_at,
    )
    published_posts = db.session.scalar(
        select(func.count()).select_from(period_posts.subquery())
    ) or 0
    events = _interaction_events(all_posts, window)
    totals = _event_totals(events)
    participants = union_all(
        select(events.c.actor_id.label("participant_id")),
        select(User.id.label("participant_id"))
        .join(Post, Post.author_id == User.id)
        .where(
            Post.id.in_(period_posts),
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        ),
    ).subquery()
    unique_participants = db.session.scalar(
        select(func.count(func.distinct(participants.c.participant_id)))
    ) or 0
    daily = _trend_rows(events, window)
    by_post_type = _grouped_metrics(events, "post_type")

    report_rows = db.session.execute(
        select(ContentReport.status, func.count(ContentReport.id))
        .where(
            ContentReport.post_id.is_not(None),
            ContentReport.created_at >= window.start_at,
            ContentReport.created_at < window.end_at,
        )
        .group_by(ContentReport.status)
        .order_by(ContentReport.status)
    ).all()
    report_status_counts = {status: count for status, count in report_rows}
    moderation_rows = db.session.execute(
        select(ModerationAction.new_status, func.count(ModerationAction.id))
        .join(ContentReport, ContentReport.id == ModerationAction.report_id)
        .where(
            ContentReport.post_id.is_not(None),
            ModerationAction.created_at >= window.start_at,
            ModerationAction.created_at < window.end_at,
        )
        .group_by(ModerationAction.new_status)
        .order_by(ModerationAction.new_status)
    ).all()
    moderation_status_counts = {status: count for status, count in moderation_rows}
    report_daily_rows = db.session.execute(
        select(
            func.date(ContentReport.created_at),
            func.count(ContentReport.id),
        )
        .where(
            ContentReport.post_id.is_not(None),
            ContentReport.created_at >= window.start_at,
            ContentReport.created_at < window.end_at,
        )
        .group_by(func.date(ContentReport.created_at))
        .order_by(func.date(ContentReport.created_at))
    ).all()
    action_daily_rows = db.session.execute(
        select(func.date(ModerationAction.created_at), func.count(ModerationAction.id))
        .join(ContentReport, ContentReport.id == ModerationAction.report_id)
        .where(
            ContentReport.post_id.is_not(None),
            ModerationAction.created_at >= window.start_at,
            ModerationAction.created_at < window.end_at,
        )
        .group_by(func.date(ModerationAction.created_at))
        .order_by(func.date(ModerationAction.created_at))
    ).all()
    reports_by_day = {
        _date_key(day): count for day, count in report_daily_rows
    }
    actions_by_day = {
        _date_key(day): count for day, count in action_daily_rows
    }
    moderation_trends = []
    current = window.start_date
    while current <= window.end_date:
        key = current.isoformat()
        moderation_trends.append(
            {
                "date": key,
                "reports_submitted": reports_by_day.get(key, 0),
                "moderation_actions": actions_by_day.get(key, 0),
            }
        )
        current += timedelta(days=1)

    return {
        "window": {
            "start_date": window.start_date.isoformat(),
            "end_date": window.end_date.isoformat(),
        },
        "totals": {
            "published_posts": published_posts,
            "reaction_events": totals["reaction"],
            "comment_events": totals["comment"],
            "repost_events": totals["repost"],
            "engagement_events": sum(totals.values()),
            "unique_content_participants": unique_participants,
        },
        "trends": daily,
        "by_post_type": by_post_type,
        "moderation": {
            "reports_submitted": sum(report_status_counts.values()),
            "reports_by_status": report_status_counts,
            "moderation_actions": sum(moderation_status_counts.values()),
            "actions_by_status": moderation_status_counts,
            "trends": moderation_trends,
        },
    }


def _date_key(value):
    return value.isoformat() if hasattr(value, "isoformat") else str(value)
