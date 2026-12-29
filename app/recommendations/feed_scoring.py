from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite, log, log1p
from flask import has_app_context
from app.recommendations.core import normalize_weights
from app.recommendations.observability import instrument_engine


DEFAULT_FEED_WEIGHTS = {
    "relationship": 25.0,
    "shared_interests": 20.0,
    "industry": 15.0,
    "topic": 10.0,
    "recency": 20.0,
    "engagement": 10.0,
}


@dataclass(frozen=True)
class FeedSignals:
    post_id: int
    author_id: int
    created_at: datetime
    relationship: float | None = None
    shared_interests: float | None = None
    industry: float | None = None
    topic: float | None = None
    recency: float | None = None
    engagement: float | None = None
    eligible: bool = True


def normalize_feed_weights(weights=None):
    return normalize_weights(weights, DEFAULT_FEED_WEIGHTS, label="feed")


def recency_signal(created_at, *, now=None, half_life_hours=72.0):
    if not isinstance(created_at, datetime):
        return None
    if not isfinite(half_life_hours) or half_life_hours <= 0:
        raise ValueError("Recency half-life must be a positive finite number.")
    now = now or datetime.now(timezone.utc)
    if created_at.tzinfo is None and now.tzinfo is not None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    elif created_at.tzinfo is not None and now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    age_hours = max((now - created_at).total_seconds() / 3600.0, 0.0)
    return 2.0 ** (-age_hours / half_life_hours)


def engagement_signal(*, reactions=0, comments=0, reposts=0, unique_users=0):
    values = (reactions, comments, reposts, unique_users)
    if any(isinstance(value, bool) or not isinstance(value, int) or value < 0 for value in values):
        raise ValueError("Engagement counts must be non-negative integers.")
    meaningful_activity = (
        unique_users * 2.0
        + comments * 2.0
        + reposts * 1.5
        + reactions * 0.5
    )
    return min(log1p(meaningful_activity) / log(101.0), 1.0)


def score_feed_candidate(candidate, *, weights=None):
    if not candidate.eligible:
        return None
    if weights is None and has_app_context():
        from app.recommendations.engine_registry import get_engine_weights

        weights = get_engine_weights("feed_intelligence")
    normalized_weights = normalize_feed_weights(weights)
    available = {
        signal: getattr(candidate, signal)
        for signal in normalized_weights
        if getattr(candidate, signal) is not None
    }
    if not available:
        return 0.0
    total_weight = sum(normalized_weights[signal] for signal in available)
    if total_weight <= 0:
        return 0.0
    score = 0.0
    for signal, value in available.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"Feed signal {signal} must be a number from 0 to 1.")
        if not isfinite(value) or value < 0 or value > 1:
            raise ValueError(f"Feed signal {signal} must be a number from 0 to 1.")
        score += normalized_weights[signal] * value
    return score / total_weight


@instrument_engine("feed_intelligence")
def rank_feed_candidates(candidates, *, weights=None, max_consecutive_author=2):
    if has_app_context():
        from app.recommendations.engine_registry import (
            get_engine_weights,
            require_engine_enabled,
        )

        require_engine_enabled("feed_intelligence")
        if weights is None:
            weights = get_engine_weights("feed_intelligence")
    if (
        isinstance(max_consecutive_author, bool)
        or not isinstance(max_consecutive_author, int)
        or max_consecutive_author < 1
    ):
        raise ValueError("The consecutive-author limit must be a positive integer.")

    scored = [
        (score_feed_candidate(candidate, weights=weights), candidate)
        for candidate in candidates
        if candidate.eligible
    ]
    scored.sort(
        key=lambda item: (
            -item[0],
            -_timestamp(item[1].created_at),
            item[1].post_id,
        )
    )

    ranked = []
    while scored:
        last_author = ranked[-1].author_id if ranked else None
        author_streak = 0
        for item in reversed(ranked):
            if item.author_id != last_author:
                break
            author_streak += 1

        selected_index = 0
        if last_author is not None and author_streak >= max_consecutive_author:
            selected_index = next(
                (
                    index
                    for index, (_, candidate) in enumerate(scored)
                    if candidate.author_id != last_author
                ),
                0,
            )
        _, selected = scored.pop(selected_index)
        ranked.append(selected)
    return ranked


def _timestamp(value):
    if not isinstance(value, datetime):
        return float("-inf")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()
