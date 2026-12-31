from dataclasses import dataclass
from datetime import datetime, timezone

from flask import current_app, url_for
from sqlalchemy import and_, case, exists, func, literal, not_, or_, select, union_all
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import aliased, joinedload

from app.extensions import db
from app.models.feed import (
    Comment,
    ContentReport,
    ModerationAction,
    Post,
    PostMedia,
    PostReaction,
    Repost,
)
from app.models.identity import Administrator, User
from app.models.networking import Connection, UserBlock
from app.models.professional import ProfessionalProfile
from app.services.activity_service import (
    RateLimitExceeded,
    consume_rate_limit,
    record_activity,
)
from app.services.media_service import (
    MediaValidationError,
    delete_media,
    open_media,
    store_feed_media,
)
from app.services.notification_service import notify
from app.network.services import are_connected, is_blocked_between


AUDIENCES = {"public", "connections"}
REACTION_TYPES = {"like", "celebrate", "support", "love", "insightful", "funny"}
REPORT_REASONS = {
    "spam",
    "harassment",
    "false_information",
    "inappropriate",
    "impersonation",
    "other",
}
REPORT_STATUSES = {"submitted", "under_review", "restricted", "dismissed", "removed"}
REPORT_TRANSITIONS = {
    "submitted": {"under_review", "restricted", "dismissed", "removed"},
    "under_review": {"restricted", "dismissed", "removed"},
    "restricted": {"under_review", "dismissed", "removed"},
    "dismissed": set(),
    "removed": set(),
}


class FeedError(ValueError):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@dataclass
class FeedPage:
    items: list
    page: int
    per_page: int
    total: int

    @property
    def pages(self):
        return (self.total + self.per_page - 1) // self.per_page

    @property
    def has_next(self):
        return self.page < self.pages

    @property
    def has_prev(self):
        return self.page > 1 and self.total > 0


def _require_active(actor):
    if actor is None or not actor.is_active:
        raise FeedError("ACCOUNT_UNAVAILABLE", "An active account is required.", 403)


def _consume(actor, action, config_key, fallback, window_seconds):
    try:
        consume_rate_limit(
            actor,
            action,
            current_app.config.get(config_key, fallback),
            window_seconds,
        )
    except RateLimitExceeded as error:
        raise FeedError("RATE_LIMITED", str(error), 429) from error


def _clean_text(value, field, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise FeedError("INVALID_FIELD", f"{field} must be text.")
    value = value.strip()
    if len(value) > limit:
        raise FeedError("FIELD_TOO_LONG", f"{field} must be {limit} characters or fewer.")
    if required and not value:
        raise FeedError("REQUIRED_FIELD", f"{field} is required.")
    return value or None


def _profile_user_is_active(user_id):
    user = db.session.get(User, user_id)
    return user is not None and user.is_active


def can_view_post(viewer_id, post):
    if post is None or post.deleted_at is not None or post.moderation_state != "visible":
        return False
    if not _profile_user_is_active(post.author_id):
        return False
    if viewer_id is not None and is_blocked_between(viewer_id, post.author_id):
        return False
    if post.audience == "public" or viewer_id == post.author_id:
        return True
    return viewer_id is not None and are_connected(viewer_id, post.author_id)


def get_viewable_post(post_id, viewer_id=None):
    post = db.session.get(Post, post_id)
    if not can_view_post(viewer_id, post):
        raise FeedError("POST_NOT_FOUND", "Post not found.", 404)
    return post


def get_owned_post(user, post_id):
    _require_active(user)
    post = db.session.scalar(
        select(Post).where(
            Post.id == post_id,
            Post.author_id == user.id,
            Post.deleted_at.is_(None),
            Post.moderation_state == "visible",
        )
    )
    if post is None:
        raise FeedError("POST_NOT_FOUND", "Post not found.", 404)
    return post


def _profile_photo_url(user_id, profile, is_visible):
    if not is_visible or profile is None or not profile.profile_photo_key:
        return None
    filename = profile.profile_photo_key.rsplit("/", 1)[-1]
    return url_for(
        "profiles.profile_media",
        user_id=user_id,
        slot="profile",
        filename=filename,
    )


def _reaction_summary(post_id):
    return [
        {"reaction_type": reaction_type, "count": count}
        for reaction_type, count in db.session.execute(
            select(
                PostReaction.reaction_type,
                func.count(func.distinct(PostReaction.user_id)),
            )
            .where(PostReaction.post_id == post_id)
            .group_by(PostReaction.reaction_type)
            .order_by(
                func.count(func.distinct(PostReaction.user_id)).desc(),
                PostReaction.reaction_type,
            )
        ).all()
    ]


def _post_summary(post, viewer_id=None, counts=None):
    author = post.author
    profile = author.professional_profile
    is_owner = viewer_id == post.author_id
    public_profile = profile is not None and profile.visibility == "public"
    if counts is not None:
        reaction_count = counts.get("reaction_count", 0)
        comment_count = counts.get("comment_count", 0)
        repost_count = counts.get("repost_count", 0)
        current_reaction = counts.get("current_reaction")
        current_reposted = counts.get("current_reposted", False)
        reaction_summary = counts.get("reaction_summary", [])
    else:
        reaction_count = db.session.scalar(
            select(func.count(func.distinct(PostReaction.user_id))).where(
                PostReaction.post_id == post.id
            )
        ) or 0
        reaction_summary = _reaction_summary(post.id)
        comment_count = db.session.scalar(
            select(func.count(Comment.id)).where(
                Comment.post_id == post.id,
                Comment.deleted_at.is_(None),
            )
        ) or 0
        repost_count = db.session.scalar(
            select(func.count(Repost.id)).where(Repost.original_post_id == post.id)
        ) or 0
        current_reaction = None
        current_reposted = False
        if viewer_id is not None:
            current_reaction = db.session.scalar(
                select(PostReaction.reaction_type).where(
                    PostReaction.post_id == post.id,
                    PostReaction.user_id == viewer_id,
                )
                .order_by(PostReaction.created_at.desc(), PostReaction.id.desc())
                .limit(1)
            )
            current_reposted = db.session.scalar(
                select(Repost.id).where(
                    Repost.original_post_id == post.id,
                    Repost.user_id == viewer_id,
                ).limit(1)
            ) is not None
    media = post.media
    return {
        "id": post.id,
        "author": {
            "id": author.id,
            "full_name": author.full_name,
            "headline": profile.headline if (public_profile or is_owner) and profile else None,
            "profile_url": f"/professionals/{author.id}",
            "profile_photo_url": _profile_photo_url(
                author.id,
                profile,
                public_profile or is_owner,
            ),
        },
        "content": post.content,
        "post_type": post.post_type,
        "audience": post.audience,
        "created_at": post.created_at.isoformat() if post.created_at else None,
        "updated_at": post.updated_at.isoformat() if post.updated_at else None,
        "media": (
            {
                "type": media.media_type,
                "content_type": media.content_type,
                "url": url_for("feed.post_media", post_id=post.id),
            }
            if media
            else None
        ),
        "reaction_count": reaction_count,
        "reaction_summary": reaction_summary,
        "comment_count": comment_count,
        "repost_count": repost_count,
        "current_reaction": current_reaction,
        "current_reposted": current_reposted,
        "is_owner": is_owner,
    }


def serialize_post(post, viewer_id=None):
    return _post_summary(post, viewer_id)


def _visible_post_conditions(viewer_id, author_id=Post.author_id):
    conditions = [
        Post.deleted_at.is_(None),
        Post.moderation_state == "visible",
        User.account_active.is_(True),
        User.suspended_at.is_(None),
    ]
    if viewer_id is None:
        conditions.append(User.email_verified_at.is_not(None))
        conditions.append(Post.audience == "public")
    else:
        conditions.append(
            or_(
                User.email_verified_at.is_not(None),
                author_id == viewer_id,
            )
        )
        connected = exists(
            select(Connection.id).where(
                or_(
                    and_(
                        Connection.user_low_id == viewer_id,
                        Connection.user_high_id == author_id,
                    ),
                    and_(
                        Connection.user_high_id == viewer_id,
                        Connection.user_low_id == author_id,
                    ),
                )
            )
        )
        blocked = exists(
            select(UserBlock.id).where(
                or_(
                    and_(UserBlock.blocker_id == viewer_id, UserBlock.blocked_id == author_id),
                    and_(UserBlock.blocker_id == author_id, UserBlock.blocked_id == viewer_id),
                )
            )
        )
        conditions.extend(
            [
                or_(
                    Post.audience == "public",
                    author_id == viewer_id,
                    and_(Post.audience == "connections", connected),
                ),
                not_(blocked),
            ]
        )
    return conditions


def _timeline_union(viewer_id):
    posts = (
        select(
            literal("post").label("kind"),
            Post.id.label("entry_id"),
            Post.created_at.label("created_at"),
            Post.id.label("post_id"),
            literal(None, type_=db.Integer).label("repost_id"),
        )
        .join(User, User.id == Post.author_id)
        .where(*_visible_post_conditions(viewer_id))
    )
    original_author = aliased(User)
    repost_conditions = [
        Repost.user_id != Repost.original_author_id,
        User.account_active.is_(True),
        User.suspended_at.is_(None),
        original_author.account_active.is_(True),
        original_author.suspended_at.is_(None),
        Post.deleted_at.is_(None),
        Post.moderation_state == "visible",
    ]
    if viewer_id is None:
        repost_conditions.append(User.email_verified_at.is_not(None))
        repost_conditions.append(original_author.email_verified_at.is_not(None))
        repost_conditions.append(Post.audience == "public")
        repost_conditions.append(Post.author_id != Repost.user_id)
    else:
        repost_conditions.append(
            or_(
                User.email_verified_at.is_not(None),
                Repost.user_id == viewer_id,
            )
        )
        repost_conditions.append(
            or_(
                original_author.email_verified_at.is_not(None),
                Post.author_id == viewer_id,
            )
        )
        connected = exists(
            select(Connection.id).where(
                or_(
                    and_(
                        Connection.user_low_id == viewer_id,
                        Connection.user_high_id == Post.author_id,
                    ),
                    and_(
                        Connection.user_high_id == viewer_id,
                        Connection.user_low_id == Post.author_id,
                    ),
                )
            )
        )
        blocked_original = exists(
            select(UserBlock.id).where(
                or_(
                    and_(UserBlock.blocker_id == viewer_id, UserBlock.blocked_id == Post.author_id),
                    and_(UserBlock.blocker_id == Post.author_id, UserBlock.blocked_id == viewer_id),
                )
            )
        )
        blocked_reposter = exists(
            select(UserBlock.id).where(
                or_(
                    and_(UserBlock.blocker_id == viewer_id, UserBlock.blocked_id == Repost.user_id),
                    and_(UserBlock.blocker_id == Repost.user_id, UserBlock.blocked_id == viewer_id),
                )
            )
        )
        repost_conditions.extend(
            [
                or_(
                    Post.audience == "public",
                    Post.author_id == viewer_id,
                    and_(Post.audience == "connections", connected),
                ),
                not_(blocked_original),
                not_(blocked_reposter),
            ]
        )
    reposts = (
        select(
            literal("repost").label("kind"),
            Repost.id.label("entry_id"),
            Repost.created_at.label("created_at"),
            Repost.original_post_id.label("post_id"),
            Repost.id.label("repost_id"),
        )
        .join(Post, Post.id == Repost.original_post_id)
        .join(User, User.id == Repost.user_id)
        .join(original_author, original_author.id == Post.author_id)
        .where(*repost_conditions)
    )
    return union_all(posts, reposts).subquery()


def _batch_post_counts(post_ids, viewer_id=None):
    if not post_ids:
        return {}
    stats = {
        post_id: {
            "reaction_count": 0,
            "reaction_summary": [],
            "comment_count": 0,
            "repost_count": 0,
            "current_reaction": None,
            "current_reposted": False,
        }
        for post_id in post_ids
    }
    for post_id, count in db.session.execute(
        select(PostReaction.post_id, func.count(func.distinct(PostReaction.user_id)))
        .where(PostReaction.post_id.in_(post_ids))
        .group_by(PostReaction.post_id)
    ).all():
        stats[post_id]["reaction_count"] = count

    for post_id, reaction_type, count in db.session.execute(
        select(
            PostReaction.post_id,
            PostReaction.reaction_type,
            func.count(func.distinct(PostReaction.user_id)),
        )
        .where(PostReaction.post_id.in_(post_ids))
        .group_by(PostReaction.post_id, PostReaction.reaction_type)
        .order_by(
            PostReaction.post_id,
            func.count(func.distinct(PostReaction.user_id)).desc(),
            PostReaction.reaction_type,
        )
    ).all():
        stats[post_id]["reaction_summary"].append(
            {"reaction_type": reaction_type, "count": count}
        )

    for post_id, count in db.session.execute(
        select(Comment.post_id, func.count(Comment.id))
        .where(Comment.post_id.in_(post_ids), Comment.deleted_at.is_(None))
        .group_by(Comment.post_id)
    ).all():
        stats[post_id]["comment_count"] = count

    for post_id, count in db.session.execute(
        select(Repost.original_post_id, func.count(Repost.id))
        .where(Repost.original_post_id.in_(post_ids))
        .group_by(Repost.original_post_id)
    ).all():
        stats[post_id]["repost_count"] = count

    if viewer_id is not None:
        for post_id, reaction_type in db.session.execute(
            select(PostReaction.post_id, PostReaction.reaction_type)
            .where(
                PostReaction.post_id.in_(post_ids),
                PostReaction.user_id == viewer_id,
            )
            .order_by(PostReaction.created_at.asc())
        ).all():
            stats[post_id]["current_reaction"] = reaction_type

        for post_id in db.session.scalars(
            select(Repost.original_post_id).where(
                Repost.original_post_id.in_(post_ids),
                Repost.user_id == viewer_id,
            )
        ).all():
            stats[post_id]["current_reposted"] = True

    return stats


def search_posts(query, *, viewer_id=None, page=1, per_page=20):
    term = (query or "").strip()
    if not term:
        raise FeedError("EMPTY_QUERY", "Enter a search term.")
    if len(term) > 120:
        raise FeedError("INVALID_QUERY", "Search terms must be 120 characters or fewer.")
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    relevance = case(
        (Post.content.ilike(pattern, escape="\\"), 0),
        (User.full_name.ilike(pattern, escape="\\"), 1),
        else_=2,
    )
    statement = (
        select(Post)
        .join(User, User.id == Post.author_id)
        .outerjoin(
            ProfessionalProfile,
            ProfessionalProfile.user_id == Post.author_id,
        )
        .options(
            joinedload(Post.author).joinedload(User.professional_profile),
            joinedload(Post.media),
        )
        .where(
            *_visible_post_conditions(viewer_id),
            or_(
                Post.content.ilike(pattern, escape="\\"),
                User.full_name.ilike(pattern, escape="\\"),
                and_(
                    ProfessionalProfile.visibility == "public",
                    ProfessionalProfile.headline.ilike(pattern, escape="\\"),
                ),
            ),
        )
        .order_by(relevance, Post.created_at.desc(), Post.id.desc())
    )
    try:
        page = max(1, int(page))
        per_page = max(1, min(50, int(per_page)))
    except (TypeError, ValueError) as error:
        raise FeedError("INVALID_PAGINATION", "Page values must be positive integers.") from error
    results = db.paginate(
        statement,
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )
    counts = _batch_post_counts([post.id for post in results.items], viewer_id)
    return FeedPage(
        items=[
            _post_summary(post, viewer_id, counts=counts.get(post.id))
            for post in results.items
        ],
        page=results.page,
        per_page=results.per_page,
        total=results.total,
    )


def list_feed(viewer_id=None, page=1, per_page=20):
    page = max(1, int(page))
    per_page = max(1, min(50, int(per_page)))
    entries = _timeline_union(viewer_id)
    total = db.session.scalar(select(func.count()).select_from(entries)) or 0
    rows = db.session.execute(
        select(entries)
        .order_by(entries.c.created_at.desc(), entries.c.kind.asc(), entries.c.entry_id.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
    ).all()
    post_ids = sorted({row.post_id for row in rows})
    repost_ids = sorted({row.repost_id for row in rows if row.repost_id is not None})
    posts_by_id = (
        {
            post.id: post
            for post in db.session.scalars(
                select(Post)
                .where(Post.id.in_(post_ids))
                .options(
                    joinedload(Post.author).joinedload(User.professional_profile),
                    joinedload(Post.media),
                )
            ).all()
        }
        if post_ids
        else {}
    )
    reposts_by_id = (
        {
            repost.id: repost
            for repost in db.session.scalars(
                select(Repost).where(Repost.id.in_(repost_ids))
            ).all()
        }
        if repost_ids
        else {}
    )
    reposter_ids = sorted({repost.user_id for repost in reposts_by_id.values()})
    reposters_by_id = (
        {
            user.id: user
            for user in db.session.scalars(
                select(User).where(User.id.in_(reposter_ids))
            ).all()
        }
        if reposter_ids
        else {}
    )
    counts_by_post = _batch_post_counts(post_ids, viewer_id)
    items = []
    for row in rows:
        post = posts_by_id.get(row.post_id)
        if post is None:
            continue
        summary = _post_summary(post, viewer_id, counts=counts_by_post.get(post.id))
        if row.kind == "post":
            item = {"kind": "post", "post": summary}
        else:
            repost = reposts_by_id.get(row.repost_id)
            reposter = reposters_by_id.get(repost.user_id) if repost else None
            if repost is None or reposter is None:
                continue
            item = {
                "kind": "repost",
                "post": summary,
                "reposted_by": {
                    "id": reposter.id,
                    "full_name": reposter.full_name,
                    "comment": repost.comment,
                },
                "reposted_at": repost.created_at.isoformat() if repost.created_at else None,
            }
        items.append(item)
    return FeedPage(items=items, page=page, per_page=per_page, total=total)


def create_post(user, content, audience="public", uploaded_file=None):
    _require_active(user)
    content = _clean_text(content, "Post content", 5000)
    if not isinstance(audience, str) or audience not in AUDIENCES:
        raise FeedError("INVALID_AUDIENCE", "Audience must be public or connections.")
    if not content and uploaded_file is None:
        raise FeedError("EMPTY_POST", "Write a post or attach an image or video.")
    _consume(user, "post_create", "RATE_LIMIT_POST_CREATE", 15, 3600)
    post = Post(author_id=user.id, content=content, audience=audience, post_type="text")
    db.session.add(post)
    storage_key = None
    try:
        db.session.flush()
        if uploaded_file is not None:
            storage_key, media_type, content_type, size = store_feed_media(post.id, uploaded_file)
            post.post_type = media_type
            post.media = PostMedia(
                storage_key=storage_key,
                media_type=media_type,
                content_type=content_type,
                size_bytes=size,
            )
        record_activity(user.id, "post_created", "post", post.id, {"audience": audience})
        db.session.commit()
    except MediaValidationError as error:
        db.session.rollback()
        if storage_key:
            delete_media(storage_key)
        raise FeedError("INVALID_MEDIA", str(error), 400) from error
    except SQLAlchemyError:
        db.session.rollback()
        if storage_key:
            delete_media(storage_key)
        raise
    return post


def update_post(user, post_id, content, audience, uploaded_file=None):
    post = get_owned_post(user, post_id)
    content = _clean_text(content, "Post content", 5000)
    if not isinstance(audience, str) or audience not in AUDIENCES:
        raise FeedError("INVALID_AUDIENCE", "Audience must be public or connections.")
    if not content and uploaded_file is None and post.media is None:
        raise FeedError("EMPTY_POST", "Write a post or attach an image or video.")
    old_key = post.media.storage_key if post.media else None
    new_key = None
    post.content = content
    post.audience = audience
    try:
        if uploaded_file is not None:
            new_key, media_type, content_type, size = store_feed_media(post.id, uploaded_file)
            if post.media is None:
                post.media = PostMedia(
                    storage_key=new_key,
                    media_type=media_type,
                    content_type=content_type,
                    size_bytes=size,
                )
            else:
                post.media.storage_key = new_key
                post.media.media_type = media_type
                post.media.content_type = content_type
                post.media.size_bytes = size
            post.post_type = media_type
        elif post.media is None:
            post.post_type = "text"
        post.updated_at = datetime.now(timezone.utc)
        record_activity(user.id, "post_updated", "post", post.id)
        db.session.commit()
    except MediaValidationError as error:
        db.session.rollback()
        if new_key:
            delete_media(new_key)
        raise FeedError("INVALID_MEDIA", str(error), 400) from error
    except SQLAlchemyError:
        db.session.rollback()
        if new_key:
            delete_media(new_key)
        raise
    if old_key and old_key != new_key:
        delete_media(old_key)
    return post


def delete_post(user, post_id):
    post = get_owned_post(user, post_id)
    media_key = post.media.storage_key if post.media else None
    if post.media is not None:
        db.session.delete(post.media)
    post.content = None
    post.deleted_at = datetime.now(timezone.utc)
    post.moderation_state = "removed"
    record_activity(user.id, "post_deleted", "post", post.id)
    db.session.commit()
    if media_key:
        delete_media(media_key)


def post_media_key(post_id, viewer_id=None):
    post = get_viewable_post(post_id, viewer_id)
    if post.media is None:
        raise FeedError("MEDIA_NOT_FOUND", "Post media not found.", 404)
    return post.media.storage_key, post.media.content_type


def add_reaction(user, post_id, reaction_type):
    _require_active(user)
    _consume(user, "interaction", "RATE_LIMIT_INTERACTION", 60, 600)
    post = get_viewable_post(post_id, user.id)
    if not isinstance(reaction_type, str) or reaction_type not in REACTION_TYPES:
        raise FeedError("INVALID_REACTION", "Unsupported reaction type.")
    if is_blocked_between(user.id, post.author_id):
        raise FeedError("USER_BLOCKED", "Interactions are unavailable.", 403)
    locked_post = db.session.scalar(
        select(Post)
        .join(User, User.id == Post.author_id)
        .where(Post.id == post.id, *_visible_post_conditions(user.id))
        .with_for_update()
    )
    if locked_post is None:
        raise FeedError("POST_NOT_FOUND", "Post not found.", 404)
    existing = list(
        db.session.scalars(
            select(PostReaction)
            .where(
                PostReaction.post_id == post.id,
                PostReaction.user_id == user.id,
            )
            .order_by(PostReaction.created_at.desc(), PostReaction.id.desc())
            .with_for_update()
        )
    )
    reaction = next(
        (item for item in existing if item.reaction_type == reaction_type),
        existing[0] if existing else None,
    )
    for previous in existing:
        if previous is not reaction:
            db.session.delete(previous)

    created = not existing
    changed = created or reaction.reaction_type != reaction_type or len(existing) > 1
    if not changed:
        return reaction, False
    if created:
        reaction = PostReaction(
            post_id=post.id,
            user_id=user.id,
            reaction_type=reaction_type,
        )
        db.session.add(reaction)
    else:
        reaction.reaction_type = reaction_type
        reaction.created_at = datetime.now(timezone.utc)

    try:
        db.session.flush()
        if created:
            notify(
                post.author_id,
                user.id,
                "post_reaction",
                "post",
                post.id,
                f"{user.full_name} reacted to your post.",
                dedupe_key=f"post-reaction:{reaction.id}:recipient:{post.author_id}",
            )
        if changed:
            record_activity(
                user.id,
                "post_reacted",
                "post",
                post.id,
                {"reaction": reaction_type},
            )
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise FeedError("DUPLICATE_REACTION", "You already added this reaction.", 409) from error
    return reaction, created


def remove_reaction(user, post_id, reaction_type):
    _require_active(user)
    post = get_viewable_post(post_id, user.id)
    locked_post = db.session.scalar(
        select(Post)
        .join(User, User.id == Post.author_id)
        .where(Post.id == post.id, *_visible_post_conditions(user.id))
        .with_for_update()
    )
    if locked_post is None:
        raise FeedError("POST_NOT_FOUND", "Post not found.", 404)
    reactions = list(
        db.session.scalars(
            select(PostReaction)
            .where(
                PostReaction.post_id == post_id,
                PostReaction.user_id == user.id,
            )
            .with_for_update()
        )
    )
    if not any(reaction.reaction_type == reaction_type for reaction in reactions):
        raise FeedError("REACTION_NOT_FOUND", "Reaction not found.", 404)
    for reaction in reactions:
        db.session.delete(reaction)
    record_activity(user.id, "post_reaction_removed", "post", post_id)
    db.session.commit()


def list_comments(post_id, viewer_id=None, page=1, per_page=20, parent_id=None):
    get_viewable_post(post_id, viewer_id)
    page = max(1, int(page))
    per_page = max(1, min(50, int(per_page)))
    if parent_id is not None:
        parent = db.session.scalar(
            select(Comment).where(Comment.id == parent_id, Comment.post_id == post_id)
        )
        if parent is None:
            raise FeedError("COMMENT_NOT_FOUND", "Comment not found.", 404)
    query = select(Comment).where(
        Comment.post_id == post_id,
        Comment.parent_id == parent_id if parent_id is not None else Comment.parent_id.is_(None),
    )
    return db.paginate(
        query.order_by(Comment.created_at.asc(), Comment.id.asc()),
        page=page,
        per_page=per_page,
        max_per_page=50,
        error_out=False,
    )


def _comment_json(comment):
    author = db.session.get(User, comment.author_id)
    return {
        "id": comment.id,
        "post_id": comment.post_id,
        "parent_id": comment.parent_id,
        "author": {"id": author.id, "full_name": author.full_name},
        "content": "[This comment was removed.]" if comment.deleted_at else comment.content,
        "created_at": comment.created_at.isoformat() if comment.created_at else None,
        "edited": comment.edited_at is not None,
    }


def serialize_comment(comment):
    return _comment_json(comment)


def add_comment(user, post_id, content, parent_id=None):
    _require_active(user)
    _consume(user, "interaction", "RATE_LIMIT_INTERACTION", 60, 600)
    post = get_viewable_post(post_id, user.id)
    content = _clean_text(content, "Comment", 3000, required=True)
    parent = None
    if parent_id is not None:
        parent = db.session.scalar(
            select(Comment).where(
                Comment.id == parent_id,
                Comment.post_id == post.id,
                Comment.deleted_at.is_(None),
            )
        )
        if parent is None:
            raise FeedError("COMMENT_NOT_FOUND", "Reply target not found.", 404)
        if is_blocked_between(user.id, parent.author_id):
            raise FeedError("USER_BLOCKED", "Replies are unavailable.", 403)
    comment = Comment(
        post_id=post.id,
        parent_id=parent.id if parent else None,
        author_id=user.id,
        content=content,
    )
    db.session.add(comment)
    db.session.flush()
    recipient_id = parent.author_id if parent else post.author_id
    notify(
        recipient_id,
        user.id,
        "comment_reply" if parent else "post_comment",
        "comment" if parent else "post",
        comment.id if parent else post.id,
        f"{user.full_name} {'replied to your comment' if parent else 'commented on your post'}.",
        dedupe_key=f"comment:{comment.id}:recipient:{recipient_id}",
    )
    record_activity(user.id, "comment_created", "comment", comment.id)
    db.session.commit()
    return comment


def update_comment(user, comment_id, content):
    _require_active(user)
    comment = db.session.scalar(
        select(Comment).where(
            Comment.id == comment_id,
            Comment.author_id == user.id,
            Comment.deleted_at.is_(None),
        )
    )
    if comment is None:
        raise FeedError("COMMENT_NOT_FOUND", "Comment not found.", 404)
    content = _clean_text(content, "Comment", 3000, required=True)
    comment.content = content
    comment.edited_at = datetime.now(timezone.utc)
    record_activity(user.id, "comment_updated", "comment", comment.id)
    db.session.commit()
    return comment


def delete_comment(user, comment_id):
    _require_active(user)
    comment = db.session.scalar(
        select(Comment).where(
            Comment.id == comment_id,
            Comment.author_id == user.id,
            Comment.deleted_at.is_(None),
        )
    )
    if comment is None:
        raise FeedError("COMMENT_NOT_FOUND", "Comment not found.", 404)
    comment.content = ""
    comment.deleted_at = datetime.now(timezone.utc)
    post_id = comment.post_id
    record_activity(user.id, "comment_deleted", "comment", comment.id)
    db.session.commit()
    return post_id


def repost_post(user, post_id, comment=None):
    _require_active(user)
    _consume(user, "interaction", "RATE_LIMIT_INTERACTION", 60, 600)
    post = get_viewable_post(post_id, user.id)
    if post.author_id == user.id:
        raise FeedError("CANNOT_REPOST_OWN_POST", "You cannot repost your own post.")
    if is_blocked_between(user.id, post.author_id):
        raise FeedError("USER_BLOCKED", "Reposting is unavailable.", 403)
    comment = _clean_text(comment, "Repost comment", 1000)
    repost = Repost(
        user_id=user.id,
        original_post_id=post.id,
        original_author_id=post.author_id,
        comment=comment,
    )
    db.session.add(repost)
    try:
        db.session.flush()
        notify(
            post.author_id,
            user.id,
            "post_repost",
            "post",
            post.id,
            f"{user.full_name} reposted your post.",
            dedupe_key=f"post-repost:{repost.id}:recipient:{post.author_id}",
        )
        record_activity(user.id, "post_reposted", "post", post.id)
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise FeedError("DUPLICATE_REPOST", "You already reposted this post.", 409) from error
    return repost


def remove_repost(user, post_id):
    _require_active(user)
    repost = db.session.scalar(
        select(Repost).where(
            Repost.user_id == user.id,
            Repost.original_post_id == post_id,
        )
    )
    if repost is None:
        raise FeedError("REPOST_NOT_FOUND", "Repost not found.", 404)
    db.session.delete(repost)
    record_activity(user.id, "post_repost_removed", "post", post_id)
    db.session.commit()


def _submit_report(reporter, post=None, reported_user=None, reason=None, details=None):
    _require_active(reporter)
    _consume(reporter, "report", "RATE_LIMIT_REPORT", 5, 3600)
    if (post is None) == (reported_user is None):
        raise FeedError("INVALID_REPORT_TARGET", "Report exactly one post or user.")
    if post is not None:
        if post.deleted_at is not None:
            raise FeedError("POST_NOT_FOUND", "Post not found.", 404)
        target_type = "post"
        target_id = post.id
    else:
        if reported_user.id == reporter.id:
            raise FeedError("SELF_REPORT", "You cannot report yourself.")
        target_type = "user"
        target_id = reported_user.id
    if not isinstance(reason, str) or reason not in REPORT_REASONS:
        raise FeedError("INVALID_REPORT_REASON", "Select a supported report reason.")
    details = _clean_text(details, "Report details", 2000)
    report = ContentReport(
        reporter_id=reporter.id,
        post_id=post.id if post else None,
        reported_user_id=reported_user.id if reported_user else None,
        reason=reason,
        details=details,
        status="submitted",
    )
    db.session.add(report)
    try:
        db.session.flush()
        record_activity(
            reporter.id,
            "content_report_submitted",
            target_type,
            target_id,
            {"report_id": report.id, "reason": reason},
        )
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise FeedError("DUPLICATE_REPORT", "You have already reported this content.", 409) from error
    return report


def report_post(user, post_id, reason, details=None):
    _require_active(user)
    post = get_viewable_post(post_id, user.id)
    return _submit_report(user, post=post, reason=reason, details=details)


def report_user(user, reported_user_id, reason, details=None):
    reported = db.session.scalar(
        select(User).where(
            User.id == reported_user_id,
            User.account_active.is_(True),
            User.email_verified_at.is_not(None),
            User.suspended_at.is_(None),
        )
    )
    if reported is None:
        raise FeedError("USER_NOT_FOUND", "Professional not found.", 404)
    return _submit_report(user, reported_user=reported, reason=reason, details=details)


def list_reports(administrator, status=None, page=1, per_page=20, *, newest_first=False):
    _require_active(administrator)
    if not isinstance(administrator, Administrator) or not administrator.is_admin:
        raise FeedError("ADMIN_REQUIRED", "Administrator access is required.", 403)
    query = select(ContentReport)
    if status:
        if not isinstance(status, str) or status not in REPORT_STATUSES:
            raise FeedError("INVALID_REPORT_STATUS", "Unsupported report status.")
        query = query.where(ContentReport.status == status)
    ordering = (
        (ContentReport.created_at.desc(), ContentReport.id.desc())
        if newest_first
        else (ContentReport.created_at.asc(), ContentReport.id.asc())
    )
    return db.paginate(
        query.order_by(*ordering),
        page=max(1, int(page)),
        per_page=max(1, min(50, int(per_page))),
        max_per_page=50,
        error_out=False,
    )


def resolve_report(administrator, report_id, new_status, note=None):
    _require_active(administrator)
    if not isinstance(administrator, Administrator) or not administrator.is_admin:
        raise FeedError("ADMIN_REQUIRED", "Administrator access is required.", 403)
    if not isinstance(new_status, str) or new_status not in REPORT_STATUSES:
        raise FeedError("INVALID_REPORT_STATUS", "Unsupported report status.")
    report = db.session.get(ContentReport, report_id)
    if report is None:
        raise FeedError("REPORT_NOT_FOUND", "Report not found.", 404)
    if new_status not in REPORT_TRANSITIONS[report.status]:
        raise FeedError("INVALID_MODERATION_TRANSITION", "That moderation transition is not allowed.", 409)
    note = _clean_text(note, "Moderation note", 2000)
    previous_status = report.status
    reported_user = (
        db.session.get(User, report.reported_user_id)
        if report.reported_user_id is not None
        else None
    )
    media_key = None
    report.status = new_status
    report.reviewer_id = administrator.id
    db.session.add(
        ModerationAction(
            report_id=report.id,
            administrator_id=administrator.id,
            previous_status=previous_status,
            new_status=new_status,
            note=note,
        )
    )
    if report.post_id is not None:
        post = db.session.get(Post, report.post_id)
        if post is not None:
            if new_status in {"restricted", "removed"}:
                post.moderation_state = new_status
                if new_status == "removed":
                    post.content = None
                    if post.media is not None:
                        media_key = post.media.storage_key
                        db.session.delete(post.media)
            elif new_status == "dismissed" and previous_status == "restricted":
                other_restrictions = db.session.scalar(
                    select(ContentReport.id).where(
                        ContentReport.post_id == post.id,
                        ContentReport.id != report.id,
                        ContentReport.status.in_(("restricted", "removed")),
                    ).limit(1)
                )
                if other_restrictions is None:
                    post.moderation_state = "visible"
    elif report.reported_user_id is not None:
        if reported_user is not None:
            if new_status in {"restricted", "removed"} and report.previous_account_active is None:
                report.previous_account_active = reported_user.account_active
                report.previous_suspended_at = reported_user.suspended_at
            if new_status == "restricted":
                if reported_user.suspended_at is None:
                    reported_user.suspended_at = datetime.now(timezone.utc)
            elif new_status == "removed":
                reported_user.account_active = False
                if reported_user.suspended_at is None:
                    reported_user.suspended_at = datetime.now(timezone.utc)
            elif new_status == "dismissed" and report.previous_account_active is not None:
                other_restrictions = db.session.scalar(
                    select(ContentReport.id).where(
                        ContentReport.reported_user_id == reported_user.id,
                        ContentReport.id != report.id,
                        ContentReport.status.in_(("restricted", "removed")),
                    ).limit(1)
                )
                if other_restrictions is None:
                    reported_user.account_active = report.previous_account_active
                    reported_user.suspended_at = report.previous_suspended_at
    target_id = report.post_id or report.reported_user_id
    target_type = "post" if report.post_id else "user"
    outcome_recipient_id = (
        reported_user.id
        if reported_user is not None
        else db.session.get(Post, report.post_id).author_id
        if report.post_id and db.session.get(Post, report.post_id) is not None
        else None
    )
    notify(
        outcome_recipient_id,
        None,
        "moderation_outcome",
        target_type,
        target_id,
        f"A report concerning your {target_type} was marked {new_status.replace('_', ' ')}.",
        dedupe_key=f"moderation-outcome:{report.id}:{new_status}:recipient:{outcome_recipient_id}",
        administrator_id=administrator.id,
    )
    notify(
        report.reporter_id,
        None,
        "report_reviewed",
        "report",
        report.id,
        f"Your report has been marked {new_status.replace('_', ' ')}.",
        dedupe_key=f"report-reviewed:{report.id}:{new_status}:recipient:{report.reporter_id}",
        administrator_id=administrator.id,
    )
    record_activity(
        None,
        "moderation_report_resolved",
        "report",
        report.id,
        {"from": previous_status, "to": new_status},
        administrator_id=administrator.id,
    )
    db.session.commit()
    if media_key:
        delete_media(media_key)
    return report


def moderation_report_json(report):
    return {
        "id": report.id,
        "post_id": report.post_id,
        "reported_user_id": report.reported_user_id,
        "reporter_id": report.reporter_id,
        "reason": report.reason,
        "details": report.details,
        "status": report.status,
        "created_at": report.created_at.isoformat() if report.created_at else None,
    }


def post_media_file(post_id, viewer_id=None):
    key, content_type = post_media_key(post_id, viewer_id)
    return open_media(key), content_type
