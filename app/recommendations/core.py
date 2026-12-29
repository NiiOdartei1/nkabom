from math import isfinite
from typing import Mapping

from sqlalchemy import and_, exists, not_, or_, select, true

from app.models.identity import User
from app.models.networking import UserBlock
from app.models.professional import ProfessionalProfile


class IntelligenceError(ValueError):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class EngineDisabledError(IntelligenceError):
    def __init__(self, engine_name):
        super().__init__(
            "ENGINE_DISABLED",
            f"The {engine_name} engine is currently disabled.",
            503,
        )


def normalize_weights(weights, defaults, *, label):
    normalized = dict(defaults)
    if weights is not None:
        if not isinstance(weights, Mapping):
            raise ValueError(f"{label} weights must be a mapping.")
        unknown = set(weights) - set(normalized)
        if unknown:
            raise ValueError(
                f"Unknown {label} signals: {', '.join(sorted(unknown))}."
            )
        for signal, value in weights.items():
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(value)
                or value < 0
            ):
                raise ValueError(
                    f"Weight for {signal} must be a finite non-negative number."
                )
            normalized[signal] = float(value)
    total = sum(normalized.values())
    if not isfinite(total) or total <= 0:
        raise ValueError(f"At least one {label} weight must be positive.")
    return {signal: weight / total for signal, weight in normalized.items()}


def validate_scoring_weights(weights, defaults, *, label):
    if not isinstance(weights, Mapping) or set(weights) != set(defaults):
        raise ValueError(f"Provide exactly these {label} signals: {', '.join(defaults)}.")
    values = {}
    for signal, value in weights.items():
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not isfinite(value)
            or value < 0
            or value > 100
        ):
            raise ValueError(f"Weight for {signal} must be between 0 and 100.")
        values[signal] = float(value)
    if sum(values.values()) <= 0:
        raise ValueError(f"At least one {label} weight must be positive.")
    total = sum(values.values())
    return {signal: value * 100.0 / total for signal, value in values.items()}


def validate_pagination(
    page,
    per_page,
    *,
    max_page,
    max_per_page,
    message=None,
):
    if isinstance(page, bool) or isinstance(per_page, bool):
        raise IntelligenceError(
            "INVALID_PAGINATION",
            message or "Page and page size must be positive integers.",
        )
    try:
        page = int(page)
        per_page = int(per_page)
    except (TypeError, ValueError) as error:
        raise IntelligenceError(
            "INVALID_PAGINATION",
            message or "Page and page size must be positive integers.",
        ) from error
    if (
        page < 1
        or page > max_page
        or per_page < 1
        or per_page > max_per_page
    ):
        raise IntelligenceError(
            "INVALID_PAGINATION",
            message
            or f"Page must be from 1 to {max_page} and page size from 1 to {max_per_page}.",
        )
    return page, per_page


def rank_explanations(reasons, limit):
    ordered = sorted(reasons, key=lambda item: (-item[0], item[1]))
    return " ".join(reason for _, reason in ordered[:limit])


def deterministic_rank(items, *, score, tie_breakers):
    return sorted(
        items,
        key=lambda item: (-score(item), *(key(item) for key in tie_breakers)),
    )


def eligible_account_conditions(user_model=User):
    return (
        user_model.account_active.is_(True),
        user_model.email_verified_at.is_not(None),
        user_model.suspended_at.is_(None),
    )


def eligible_public_profile_conditions(
    profile_model=ProfessionalProfile,
    user_model=User,
):
    return (
        profile_model.visibility == "public",
        *eligible_account_conditions(user_model),
    )


def not_blocked_condition(viewer_id, candidate_user_id, block_model=UserBlock):
    if viewer_id is None:
        return true()
    blocked = exists(
        select(block_model.id).where(
            or_(
                and_(
                    block_model.blocker_id == viewer_id,
                    block_model.blocked_id == candidate_user_id,
                ),
                and_(
                    block_model.blocker_id == candidate_user_id,
                    block_model.blocked_id == viewer_id,
                ),
            )
        )
    )
    return not_(blocked)


def api_error_payload(error):
    return {"error": {"code": error.code, "message": str(error)}}

