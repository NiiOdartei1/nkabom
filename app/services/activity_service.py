from datetime import datetime, timedelta, timezone
from hashlib import sha256

from flask import request
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.extensions import db
from app.models.security import ActivityAuditEvent, RateLimitBucket


class RateLimitExceeded(ValueError):
    pass


def record_activity(
    actor_id,
    event_type,
    target_type,
    target_id,
    details=None,
    *,
    administrator_id=None,
):
    if actor_id is not None and administrator_id is not None:
        raise ValueError("An activity audit event can have only one account actor.")
    event = ActivityAuditEvent(
        actor_id=actor_id,
        administrator_id=administrator_id,
        event_type=event_type,
        target_type=target_type,
        target_id=target_id,
        details=details,
    )
    db.session.add(event)
    return event


def consume_rate_limit(actor, action, limit, window_seconds):
    if limit <= 0 or window_seconds <= 0:
        raise RuntimeError("Rate-limit settings must be positive.")
    if actor is not None:
        subject = f"user:{actor.id}"
    else:
        subject = f"ip:{request.remote_addr or 'unknown'}"
    subject_hash = sha256(subject.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    bucket_epoch = int(now.timestamp()) // window_seconds * window_seconds
    window_start = datetime.fromtimestamp(bucket_epoch, timezone.utc)
    dialect = db.session.get_bind().dialect.name
    if dialect == "postgresql":
        insert = postgres_insert
    elif dialect == "sqlite":
        insert = sqlite_insert
    else:
        raise RuntimeError(f"Rate limiting is not configured for database dialect {dialect}.")

    statement = insert(RateLimitBucket).values(
        action=action,
        subject_hash=subject_hash,
        window_start=window_start,
        count=1,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[
            RateLimitBucket.action,
            RateLimitBucket.subject_hash,
            RateLimitBucket.window_start,
        ],
        set_={"count": RateLimitBucket.count + 1},
    ).returning(RateLimitBucket.count)
    count = db.session.execute(statement).scalar_one()
    db.session.execute(
        delete(RateLimitBucket).where(
            RateLimitBucket.window_start < now - timedelta(days=2)
        )
    )
    db.session.commit()

    if count > limit:
        raise RateLimitExceeded("Too many requests. Please wait before trying again.")
    return count
