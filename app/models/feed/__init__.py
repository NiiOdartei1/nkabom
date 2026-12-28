from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint, text

from app.extensions import db


class Post(db.Model):
    __tablename__ = "feed_posts"
    __table_args__ = (
        UniqueConstraint("id", "author_id", name="uq_feed_post_id_author"),
        CheckConstraint("audience IN ('public', 'connections')", name="ck_feed_post_audience"),
        CheckConstraint("post_type IN ('text', 'image', 'video')", name="ck_feed_post_type"),
        CheckConstraint(
            "moderation_state IN ('visible', 'restricted', 'removed')",
            name="ck_feed_post_moderation_state",
        ),
        Index("ix_feed_posts_author_created", "author_id", "created_at"),
        Index("ix_feed_posts_audience_created", "audience", "moderation_state", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    author_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    post_type = db.Column(db.String(12), nullable=False, default="text", server_default="text")
    content = db.Column(db.Text)
    audience = db.Column(db.String(16), nullable=False, default="public", server_default="public")
    moderation_state = db.Column(
        db.String(16), nullable=False, default="visible", server_default="visible"
    )
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )

    author = db.relationship("User", foreign_keys=[author_id])
    media = db.relationship(
        "PostMedia",
        back_populates="post",
        uselist=False,
        cascade="all, delete-orphan",
    )


class PostMedia(db.Model):
    __tablename__ = "feed_post_media"
    __table_args__ = (
        CheckConstraint("media_type IN ('image', 'video')", name="ck_feed_media_type"),
        CheckConstraint("size_bytes > 0", name="ck_feed_media_positive_size"),
    )

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(
        db.Integer,
        db.ForeignKey("feed_posts.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    storage_key = db.Column(db.String(512), nullable=False, unique=True)
    media_type = db.Column(db.String(8), nullable=False)
    content_type = db.Column(db.String(40), nullable=False)
    size_bytes = db.Column(db.BigInteger, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())

    post = db.relationship("Post", back_populates="media")


class PostReaction(db.Model):
    __tablename__ = "feed_post_reactions"
    __table_args__ = (
        UniqueConstraint("post_id", "user_id", "reaction_type", name="uq_post_user_reaction"),
        CheckConstraint(
            "reaction_type IN ('like', 'support', 'celebrate', 'insightful')",
            name="ck_feed_reaction_type",
        ),
        Index("ix_feed_reactions_post_created", "post_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(
        db.Integer, db.ForeignKey("feed_posts.id", ondelete="CASCADE"), nullable=False
    )
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    reaction_type = db.Column(db.String(16), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())


class Comment(db.Model):
    __tablename__ = "feed_comments"
    __table_args__ = (
        UniqueConstraint("id", "post_id", name="uq_feed_comment_id_post"),
        ForeignKeyConstraint(
            ["parent_id", "post_id"],
            ["feed_comments.id", "feed_comments.post_id"],
            name="fk_feed_comment_parent_same_post",
        ),
        Index("ix_feed_comments_post_parent_created", "post_id", "parent_id", "created_at"),
        Index("ix_feed_comments_author_created", "author_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(
        db.Integer, db.ForeignKey("feed_posts.id", ondelete="CASCADE"), nullable=False
    )
    parent_id = db.Column(db.Integer)
    author_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    content = db.Column(db.String(3000), nullable=False)
    edited_at = db.Column(db.DateTime(timezone=True))
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())

    author = db.relationship("User", foreign_keys=[author_id])


class Repost(db.Model):
    __tablename__ = "feed_reposts"
    __table_args__ = (
        UniqueConstraint("user_id", "original_post_id", name="uq_feed_repost_user_original"),
        CheckConstraint(
            "user_id != original_author_id",
            name="ck_feed_repost_not_original_author",
        ),
        Index("ix_feed_reposts_user_created", "user_id", "created_at"),
        Index("ix_feed_reposts_original_created", "original_post_id", "created_at"),
        ForeignKeyConstraint(
            ["original_post_id", "original_author_id"],
            ["feed_posts.id", "feed_posts.author_id"],
            name="fk_feed_repost_original_author",
            ondelete="CASCADE",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    original_post_id = db.Column(db.Integer, nullable=False)
    original_author_id = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.String(1000))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())


class ContentReport(db.Model):
    __tablename__ = "content_reports"
    __table_args__ = (
        CheckConstraint(
            "post_id IS NULL OR reported_user_id IS NULL",
            name="ck_report_exactly_one_target",
        ),
        CheckConstraint(
            "status IN ('submitted', 'under_review', 'restricted', 'dismissed', 'removed')",
            name="ck_report_status",
        ),
        Index(
            "uq_reporter_post",
            "reporter_id",
            "post_id",
            unique=True,
            sqlite_where=text("post_id IS NOT NULL"),
            postgresql_where=text("post_id IS NOT NULL"),
        ),
        Index(
            "uq_reporter_user",
            "reporter_id",
            "reported_user_id",
            unique=True,
            sqlite_where=text("reported_user_id IS NOT NULL"),
            postgresql_where=text("reported_user_id IS NOT NULL"),
        ),
        Index("ix_content_reports_post_status", "post_id", "status"),
        Index("ix_content_reports_user_status", "reported_user_id", "status"),
        Index("ix_content_reports_status_created", "status", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    reporter_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    post_id = db.Column(db.Integer, db.ForeignKey("feed_posts.id", ondelete="SET NULL"))
    reported_user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL")
    )
    reason = db.Column(db.String(40), nullable=False)
    details = db.Column(db.String(2000))
    status = db.Column(db.String(16), nullable=False, default="submitted", server_default="submitted")
    reviewer_id = db.Column(
        db.Integer, db.ForeignKey("administrators.id", ondelete="SET NULL")
    )
    previous_account_active = db.Column(db.Boolean)
    previous_suspended_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=db.func.now(),
        onupdate=db.func.now(),
    )


class ModerationAction(db.Model):
    __tablename__ = "feed_moderation_actions"
    __table_args__ = (
        Index("ix_moderation_actions_report_created", "report_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    report_id = db.Column(
        db.Integer, db.ForeignKey("content_reports.id", ondelete="CASCADE"), nullable=False
    )
    administrator_id = db.Column(
        db.Integer,
        db.ForeignKey("administrators.id", ondelete="RESTRICT"),
        nullable=False,
    )
    previous_status = db.Column(db.String(16), nullable=False)
    new_status = db.Column(db.String(16), nullable=False)
    note = db.Column(db.String(2000))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())
