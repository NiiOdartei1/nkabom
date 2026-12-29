from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, union_all

from app.extensions import db
from app.feed.services import _visible_post_conditions
from app.models.feed import Comment, Post, PostReaction, Repost
from app.models.identity import User


MAX_ENGAGEMENT_POSTS = 50
DEFAULT_ENGAGEMENT_WINDOW = timedelta(days=7)


@dataclass(frozen=True)
class FeedEngagement:
    reaction_count: int
    comment_count: int
    repost_count: int
    unique_engaged_users: int


def aggregate_feed_engagement(post_ids, *, viewer_id=None, since=None):
    post_ids = sorted(set(post_ids))
    if len(post_ids) > MAX_ENGAGEMENT_POSTS:
        raise ValueError(f"At most {MAX_ENGAGEMENT_POSTS} posts can be aggregated at once.")
    if any(isinstance(post_id, bool) or not isinstance(post_id, int) or post_id < 1 for post_id in post_ids):
        raise ValueError("Post IDs must be positive integers.")
    if not post_ids:
        return {}
    if since is None:
        since = datetime.now(timezone.utc) - DEFAULT_ENGAGEMENT_WINDOW
    if not isinstance(since, datetime):
        raise ValueError("The engagement window start must be a datetime.")

    eligible_post_ids = set(
        db.session.scalars(
            select(Post.id)
            .join(User, User.id == Post.author_id)
            .where(
                Post.id.in_(post_ids),
                *_visible_post_conditions(viewer_id),
            )
        ).all()
    )
    if not eligible_post_ids:
        return {}

    counts = {
        post_id: {
            "reaction_count": 0,
            "comment_count": 0,
            "repost_count": 0,
            "unique_engaged_users": 0,
        }
        for post_id in eligible_post_ids
    }
    for post_id, count in db.session.execute(
        select(PostReaction.post_id, func.count(PostReaction.id))
        .join(User, User.id == PostReaction.user_id)
        .join(Post, Post.id == PostReaction.post_id)
        .where(
            PostReaction.post_id.in_(eligible_post_ids),
            PostReaction.created_at >= since,
            PostReaction.user_id != Post.author_id,
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        )
        .group_by(PostReaction.post_id)
    ).all():
        counts[post_id]["reaction_count"] = count

    for post_id, count in db.session.execute(
        select(Comment.post_id, func.count(Comment.id))
        .join(User, User.id == Comment.author_id)
        .join(Post, Post.id == Comment.post_id)
        .where(
            Comment.post_id.in_(eligible_post_ids),
            Comment.deleted_at.is_(None),
            Comment.created_at >= since,
            Comment.author_id != Post.author_id,
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        )
        .group_by(Comment.post_id)
    ).all():
        counts[post_id]["comment_count"] = count

    for post_id, count in db.session.execute(
        select(Repost.original_post_id, func.count(Repost.id))
        .join(User, User.id == Repost.user_id)
        .join(Post, Post.id == Repost.original_post_id)
        .where(
            Repost.original_post_id.in_(eligible_post_ids),
            Repost.created_at >= since,
            Repost.user_id != Post.author_id,
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        )
        .group_by(Repost.original_post_id)
    ).all():
        counts[post_id]["repost_count"] = count

    engaged_users = union_all(
        select(PostReaction.post_id.label("post_id"), PostReaction.user_id.label("user_id"))
        .join(User, User.id == PostReaction.user_id)
        .join(Post, Post.id == PostReaction.post_id)
        .where(
            PostReaction.post_id.in_(eligible_post_ids),
            PostReaction.created_at >= since,
            PostReaction.user_id != Post.author_id,
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        ),
        select(Comment.post_id.label("post_id"), Comment.author_id.label("user_id"))
        .join(User, User.id == Comment.author_id)
        .join(Post, Post.id == Comment.post_id)
        .where(
            Comment.post_id.in_(eligible_post_ids),
            Comment.deleted_at.is_(None),
            Comment.created_at >= since,
            Comment.author_id != Post.author_id,
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        ),
        select(Repost.original_post_id.label("post_id"), Repost.user_id.label("user_id"))
        .join(User, User.id == Repost.user_id)
        .join(Post, Post.id == Repost.original_post_id)
        .where(
            Repost.original_post_id.in_(eligible_post_ids),
            Repost.created_at >= since,
            Repost.user_id != Post.author_id,
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        ),
    ).subquery()
    unique_users_by_post = {}
    for post_id, user_id in db.session.execute(
        select(engaged_users.c.post_id, engaged_users.c.user_id).distinct()
    ).all():
        unique_users_by_post.setdefault(post_id, set()).add(user_id)

    return {
        post_id: FeedEngagement(
            reaction_count=values["reaction_count"],
            comment_count=values["comment_count"],
            repost_count=values["repost_count"],
            unique_engaged_users=len(unique_users_by_post.get(post_id, set())),
        )
        for post_id, values in counts.items()
    }
