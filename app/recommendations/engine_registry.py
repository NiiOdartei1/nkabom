from flask import current_app, has_app_context
from sqlalchemy import select

from app.extensions import db
from app.models.intelligence import RecommendationEngineSetting
from app.recommendations.core import (
    EngineDisabledError,
    IntelligenceError,
    normalize_weights,
    validate_scoring_weights,
)
from app.recommendations.engagement_scoring import ENGAGEMENT_SCORE_WEIGHTS
from app.recommendations.career_scoring import DEFAULT_CAREER_WEIGHTS
from app.recommendations.feed_scoring import DEFAULT_FEED_WEIGHTS
from app.recommendations.network_scoring import DEFAULT_NETWORK_WEIGHTS
from app.recommendations.observability import metrics_snapshot
from app.recommendations.scoring import DEFAULT_SIGNAL_WEIGHTS


_ENGINE_DEFINITIONS = {
    "professional_discovery": {
        "name": "Professional Discovery",
        "description": "Ranks eligible public professionals using profile and network signals.",
        "enabled_by_default": True,
        "setting_enabled": True,
        "weight_config": "PROFESSIONAL_DISCOVERY_WEIGHTS",
        "weights": DEFAULT_SIGNAL_WEIGHTS,
        "production_path": True,
    },
    "career_matching": {
        "name": "Career Matching",
        "description": "Matches professionals to public jobs and authorized recruiters to candidates.",
        "enabled_by_default": True,
        "setting_enabled": True,
        "weight_config": "CAREER_MATCHING_WEIGHTS",
        "weights": DEFAULT_CAREER_WEIGHTS,
        "production_path": True,
    },
    "networking": {
        "name": "Networking Intelligence",
        "description": "Ranks eligible potential connections using permitted professional context.",
        "enabled_by_default": True,
        "setting_enabled": True,
        "weight_config": "NETWORK_INTELLIGENCE_WEIGHTS",
        "weights": DEFAULT_NETWORK_WEIGHTS,
        "production_path": True,
    },
    "feed_intelligence": {
        "name": "Feed Intelligence",
        "description": "Experimental scoring utilities; the production feed remains chronological.",
        "enabled_by_default": False,
        "setting_enabled": True,
        "weight_config": "FEED_INTELLIGENCE_WEIGHTS",
        "weights": DEFAULT_FEED_WEIGHTS,
        "production_path": False,
    },
    "engagement_intelligence": {
        "name": "Engagement Intelligence",
        "description": "Aggregates existing content interactions for professional and admin analytics.",
        "enabled_by_default": True,
        "setting_enabled": False,
        "weight_config": None,
        "weights": ENGAGEMENT_SCORE_WEIGHTS,
        "production_path": True,
    },
}


def _engine_definition(engine_key):
    definition = _ENGINE_DEFINITIONS.get(engine_key)
    if definition is None:
        raise IntelligenceError(
            "UNKNOWN_ENGINE",
            "The requested intelligence engine is not registered.",
            404,
        )
    return definition


def _setting(engine_key):
    if not has_app_context():
        return None
    return db.session.get(RecommendationEngineSetting, engine_key)


def _raw_weights(engine_key, definition, setting=None):
    weights = setting.weights if setting is not None and setting.weights is not None else None
    if weights is None and definition["weight_config"] and has_app_context():
        weights = current_app.config.get(definition["weight_config"])
    if weights is None:
        weights = definition["weights"]
    try:
        normalize_weights(weights, definition["weights"], label=engine_key)
    except ValueError as error:
        raise IntelligenceError(
            "INVALID_ENGINE_CONFIGURATION",
            f"Configured weights for {engine_key} are invalid.",
            500,
        ) from error
    result = dict(definition["weights"])
    result.update(weights)
    return result


def _current_weights(engine_key, definition, setting=None):
    return normalize_weights(
        _raw_weights(engine_key, definition, setting),
        definition["weights"],
        label=engine_key,
    )


def _display_weights(normalized):
    weights = {
        signal: round(value * 100.0, 2)
        for signal, value in normalized.items()
    }
    largest_signal = max(normalized, key=normalized.get)
    weights[largest_signal] = round(
        weights[largest_signal] + 100.0 - sum(weights.values()),
        2,
    )
    return weights


def get_engine_weights(engine_key):
    definition = _engine_definition(engine_key)
    setting = _setting(engine_key)
    return _raw_weights(engine_key, definition, setting)


def is_engine_enabled(engine_key):
    definition = _engine_definition(engine_key)
    setting = _setting(engine_key)
    if setting is not None:
        return setting.enabled
    if definition["weight_config"] == "FEED_INTELLIGENCE_WEIGHTS" and has_app_context():
        return bool(current_app.config.get("FEED_INTELLIGENCE_ENABLED", False))
    return definition["enabled_by_default"]


def require_engine_enabled(engine_key):
    if not is_engine_enabled(engine_key):
        raise EngineDisabledError(_engine_definition(engine_key)["name"])


def _enabled_setting(setting, definition):
    if setting is not None:
        return setting.enabled
    if (
        definition["weight_config"] == "FEED_INTELLIGENCE_WEIGHTS"
        and has_app_context()
    ):
        return bool(current_app.config.get("FEED_INTELLIGENCE_ENABLED", False))
    return definition["enabled_by_default"]


def get_engine_registry():
    settings = {
        setting.engine_key: setting
        for setting in db.session.scalars(
            select(RecommendationEngineSetting)
        ).all()
    } if has_app_context() else {}
    operational = metrics_snapshot()
    engines = []
    for engine_key, definition in _ENGINE_DEFINITIONS.items():
        setting = settings.get(engine_key)
        enabled = _enabled_setting(setting, definition)
        normalized = _current_weights(engine_key, definition, setting)
        weights = _display_weights(normalized)
        performance = operational.get(engine_key, {})
        errors = performance.get("error_count", 0)
        engines.append(
            {
                "key": engine_key,
                "name": definition["name"],
                "description": definition["description"],
                "enabled": enabled,
                "controllable": definition["setting_enabled"],
                "production_path": definition["production_path"],
                "health": (
                    "disabled"
                    if not enabled
                    else "degraded"
                    if errors
                    else "healthy"
                    if performance.get("request_count")
                    else "awaiting_requests"
                ),
                "weights": weights,
                "performance": performance,
            }
        )
    return engines


def update_engine_setting(engine_key, *, enabled=None, weights=None, updated_by=None):
    definition = _engine_definition(engine_key)
    if not definition["setting_enabled"]:
        raise IntelligenceError(
            "ENGINE_SETTINGS_READ_ONLY",
            "Settings for this engine cannot be changed.",
            403,
        )
    if enabled is not None and not isinstance(enabled, bool):
        raise IntelligenceError(
            "INVALID_ENGINE_SETTING",
            "Engine enabled must be a boolean.",
        )
    setting = _setting(engine_key)
    current_enabled = _enabled_setting(setting, definition)
    if enabled is None and weights is None:
        raise IntelligenceError(
            "INVALID_ENGINE_SETTING",
            "Provide an enabled value or scoring weights.",
        )
    if weights is not None:
        try:
            weights = validate_scoring_weights(
                weights,
                definition["weights"],
                label=engine_key,
            )
        except ValueError as error:
            raise IntelligenceError(
                "INVALID_ENGINE_WEIGHTS",
                str(error),
            ) from error
    else:
        current = _current_weights(engine_key, definition, setting)
        weights = {signal: value * 100.0 for signal, value in current.items()}

    if setting is None:
        setting = RecommendationEngineSetting(engine_key=engine_key)
        db.session.add(setting)
    setting.enabled = current_enabled if enabled is None else enabled
    setting.weights = weights
    setting.updated_by_id = getattr(updated_by, "id", None)
    return setting

