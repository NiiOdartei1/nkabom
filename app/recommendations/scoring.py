import re
from dataclasses import dataclass
from typing import Mapping

from app.recommendations.core import normalize_weights, rank_explanations


DEFAULT_SIGNAL_WEIGHTS = {
    "skills": 30.0,
    "interests": 20.0,
    "industry": 15.0,
    "mutual_connections": 15.0,
    "experience": 10.0,
    "location": 5.0,
    "profile_completeness": 5.0,
}

_LOW_QUALITY_LABELS = {"-", "n/a", "na", "none", "not specified", "unknown"}
_TITLE_LEVEL_WORDS = {
    "associate",
    "assistant",
    "chief",
    "intern",
    "junior",
    "lead",
    "principal",
    "senior",
    "staff",
}


@dataclass(frozen=True)
class LocationSignal:
    country_code: str | None
    region_id: int | None
    district_id: int | None
    locality_id: int | None


@dataclass(frozen=True)
class ProfessionalSignals:
    skills: frozenset[str] | None
    interests: frozenset[str]
    industry_id: int | None
    experience_terms: frozenset[str] | None
    location: LocationSignal | None
    profile_completeness: float


@dataclass(frozen=True)
class ScoringResult:
    score: float
    explanation: str
    signal_scores: Mapping[str, float]


def normalize_label(value):
    if not isinstance(value, str):
        return None
    normalized = " ".join(value.casefold().split())
    if normalized in _LOW_QUALITY_LABELS:
        return None
    return normalized or None


def experience_terms(title):
    if not isinstance(title, str):
        return frozenset()
    return frozenset(
        token
        for token in re.findall(r"[a-z0-9]+", title.casefold())
        if len(token) > 1 and token not in _TITLE_LEVEL_WORDS
    )


def _jaccard_similarity(first, second):
    if not first or not second:
        return None
    return len(first & second) / len(first | second)


def _location_similarity(first, second):
    if first is None or second is None:
        return None
    if first.locality_id is not None and first.locality_id == second.locality_id:
        return 1.0
    if first.district_id is not None and first.district_id == second.district_id:
        return 0.75
    if first.region_id is not None and first.region_id == second.region_id:
        return 0.5
    if (
        first.country_code
        and second.country_code
        and first.country_code.casefold() == second.country_code.casefold()
    ):
        return 0.25
    return 0.0


def normalize_signal_weights(weights=None):
    return normalize_weights(
        weights,
        DEFAULT_SIGNAL_WEIGHTS,
        label="recommendation",
    )


def score_professional_pair(
    viewer: ProfessionalSignals,
    candidate: ProfessionalSignals,
    *,
    mutual_connection_count=None,
    weights=None,
):
    weights = normalize_signal_weights(weights)
    scores = {
        "skills": _jaccard_similarity(viewer.skills, candidate.skills),
        "interests": _jaccard_similarity(viewer.interests, candidate.interests),
        "industry": (
            float(viewer.industry_id == candidate.industry_id)
            if viewer.industry_id is not None and candidate.industry_id is not None
            else None
        ),
        "mutual_connections": (
            min(max(mutual_connection_count, 0) / 5.0, 1.0)
            if mutual_connection_count is not None
            else None
        ),
        "experience": _jaccard_similarity(
            viewer.experience_terms,
            candidate.experience_terms,
        ),
        "location": _location_similarity(viewer.location, candidate.location),
        "profile_completeness": min(max(candidate.profile_completeness, 0.0), 1.0),
    }

    score = sum(
        weights[signal] * value
        for signal, value in scores.items()
        if value is not None
    )
    reasons = []
    skill_overlap = (
        len(viewer.skills & candidate.skills)
        if viewer.skills is not None and candidate.skills is not None
        else 0
    )
    interest_overlap = len(viewer.interests & candidate.interests)
    mutual_count = max(mutual_connection_count or 0, 0)

    if skill_overlap:
        label = "skill" if skill_overlap == 1 else "skills"
        reasons.append(
            (weights["skills"] * scores["skills"], f"Shares {skill_overlap} professional {label} with you.")
        )
    if interest_overlap:
        label = "interest" if interest_overlap == 1 else "interests"
        reasons.append(
            (
                weights["interests"] * scores["interests"],
                f"Shares {interest_overlap} professional {label} with you.",
            )
        )
    if scores["industry"] == 1.0:
        reasons.append((weights["industry"], "Works in your industry."))
    if mutual_count:
        label = "connection" if mutual_count == 1 else "connections"
        reasons.append((weights["mutual_connections"] * scores["mutual_connections"], f"You have {mutual_count} mutual {label}."))
    if scores["experience"]:
        reasons.append(
            (
                weights["experience"] * scores["experience"],
                "Has experience related to your professional background.",
            )
        )
    if scores["location"]:
        reasons.append(
            (
                weights["location"] * scores["location"],
                "Shares your publicly visible location.",
            )
        )
    if candidate.profile_completeness >= 0.6:
        reasons.append(
            (
                weights["profile_completeness"] * scores["profile_completeness"],
                "Has a detailed public professional profile.",
            )
        )

    explanation = rank_explanations(reasons, 2)
    if not explanation:
        explanation = (
            "No close profile match is available yet; explore this public professional."
        )
    return ScoringResult(
        score=score,
        explanation=explanation,
        signal_scores={
            signal: value for signal, value in scores.items() if value is not None
        },
    )
