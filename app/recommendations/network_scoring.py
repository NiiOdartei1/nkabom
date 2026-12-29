import re
from dataclasses import dataclass
from typing import Mapping

from app.recommendations.core import normalize_weights, rank_explanations


DEFAULT_NETWORK_WEIGHTS = {
    "mutual_connections": 25.0,
    "shared_organizations": 15.0,
    "shared_skills": 15.0,
    "shared_industry": 10.0,
    "shared_interests": 10.0,
    "relevant_experience": 10.0,
    "second_degree": 8.0,
    "location": 5.0,
    "follow_relevance": 2.0,
}


@dataclass(frozen=True)
class NetworkCandidateSignals:
    skill_names: frozenset[str] | None
    interest_names: frozenset[str]
    industry_id: int | None
    experience_terms: frozenset[str] | None
    organization_ids: frozenset[int]
    country_code: str | None
    region_id: int | None
    district_id: int | None
    locality_id: int | None


@dataclass(frozen=True)
class NetworkViewerSignals:
    skill_names: frozenset[str] | None
    interest_names: frozenset[str]
    industry_id: int | None
    experience_terms: frozenset[str] | None
    organization_ids: frozenset[int]
    country_code: str | None
    region_id: int | None
    district_id: int | None
    locality_id: int | None


@dataclass(frozen=True)
class NetworkScoringResult:
    score: float
    explanation: str
    categories: tuple[str, ...]
    signal_scores: Mapping[str, float]


def normalize_network_name(value):
    if not isinstance(value, str):
        return None
    normalized = " ".join(value.casefold().split())
    if normalized in {"", "-", "n/a", "na", "none", "not specified", "unknown"}:
        return None
    return normalized


def experience_terms(value):
    if not isinstance(value, str):
        return frozenset()
    return frozenset(
        term
        for term in re.findall(r"[a-z0-9]+", value.casefold())
        if len(term) > 2
        and term not in {"assistant", "associate", "senior", "junior", "lead", "principal", "chief"}
    )


def normalize_network_weights(weights=None):
    return normalize_weights(
        weights,
        DEFAULT_NETWORK_WEIGHTS,
        label="network",
    )


def _jaccard(first, second):
    if not first or not second:
        return None
    return len(first & second) / len(first | second)


def _location_score(viewer, candidate):
    if viewer.locality_id is not None and candidate.locality_id is not None:
        if viewer.locality_id == candidate.locality_id:
            return 1.0
    if viewer.district_id is not None and candidate.district_id is not None:
        if viewer.district_id == candidate.district_id:
            return 0.75
    if viewer.region_id is not None and candidate.region_id is not None:
        if viewer.region_id == candidate.region_id:
            return 0.5
    if (
        viewer.country_code
        and candidate.country_code
        and viewer.country_code.casefold() == candidate.country_code.casefold()
    ):
        return 0.25
    return None


def score_network_candidate(
    viewer,
    candidate,
    *,
    mutual_connection_count=0,
    second_degree_count=0,
    follow_relevance_count=0,
    weights=None,
):
    weights = normalize_network_weights(weights)

    skill_overlap = _jaccard(viewer.skill_names, candidate.skill_names)
    interest_overlap = _jaccard(viewer.interest_names, candidate.interest_names)
    organization_overlap = _jaccard(
        viewer.organization_ids,
        candidate.organization_ids,
    )
    industry_score = (
        float(viewer.industry_id == candidate.industry_id)
        if viewer.industry_id is not None and candidate.industry_id is not None
        else None
    )
    experience_score = _jaccard(
        viewer.experience_terms,
        candidate.experience_terms,
    )
    location_score = _location_score(viewer, candidate)

    raw_scores = {
        "mutual_connections": (
            min(max(mutual_connection_count, 0) / 5.0, 1.0)
            if mutual_connection_count is not None
            else None
        ),
        "shared_organizations": organization_overlap,
        "shared_skills": skill_overlap,
        "shared_industry": industry_score,
        "shared_interests": interest_overlap,
        "relevant_experience": experience_score,
        "second_degree": (
            min(max(second_degree_count, 0) / 5.0, 1.0)
            if second_degree_count is not None
            else None
        ),
        "location": location_score,
        "follow_relevance": (
            min(max(follow_relevance_count, 0) / 5.0, 1.0)
            if follow_relevance_count is not None
            else None
        ),
    }
    available = {
        signal: value
        for signal, value in raw_scores.items()
        if value is not None
    }
    available_total = sum(weights[signal] for signal in available)
    renormalized = (
        {signal: weights[signal] / available_total for signal in available}
        if available_total > 0
        else {signal: 0.0 for signal in weights}
    )
    score = sum(
        renormalized.get(signal, 0.0) * value
        for signal, value in available.items()
    )

    reasons = []
    categories = []

    mutual_count = max(mutual_connection_count or 0, 0)
    if mutual_count:
        reasons.append(
            (
                renormalized["mutual_connections"],
                f"You have {mutual_count} mutual connection{'s' if mutual_count != 1 else ''}.",
            )
        )
        categories.append("People You May Know")

    shared_org_count = len(viewer.organization_ids & candidate.organization_ids)
    if shared_org_count:
        reasons.append(
            (
                renormalized["shared_organizations"],
                f"Shares {shared_org_count} public organization membership{'s' if shared_org_count != 1 else ''}.",
            )
        )
        categories.append("Shared Organization Connections")

    shared_skill_count = (
        len(viewer.skill_names & candidate.skill_names)
        if viewer.skill_names is not None and candidate.skill_names is not None
        else 0
    )
    if shared_skill_count:
        reasons.append(
            (
                renormalized["shared_skills"],
                f"Shares {shared_skill_count} professional skill{'s' if shared_skill_count != 1 else ''}.",
            )
        )
        categories.append("Similar Professionals")

    if industry_score == 1.0:
        reasons.append((renormalized["shared_industry"], "Works in your industry."))
        categories.append("Professionals in Your Industry")

    shared_interest_count = len(viewer.interest_names & candidate.interest_names)
    if shared_interest_count:
        reasons.append(
            (
                renormalized["shared_interests"],
                f"Shares {shared_interest_count} professional interest{'s' if shared_interest_count != 1 else ''}.",
            )
        )
        categories.append("Professionals With Similar Interests")

    if experience_score is not None and experience_score >= 0.25:
        reasons.append(
            (
                renormalized["relevant_experience"],
                "Has relevant professional experience.",
            )
        )

    if second_degree_count:
        reasons.append(
            (
                renormalized["second_degree"],
                f"Is connected to {second_degree_count} person{'s' if second_degree_count != 1 else ''} in your extended network.",
            )
        )
        categories.append("Professionals in Your Extended Network")

    if follow_relevance_count:
        reasons.append(
            (
                renormalized["follow_relevance"],
                "Is followed by people in your professional network.",
            )
        )

    if location_score is not None and location_score >= 0.5:
        reasons.append(
            (
                renormalized["location"],
                "Shares your publicly visible location.",
            )
        )

    explanation = rank_explanations(reasons, 3)
    if not explanation:
        explanation = "No strong network connection is available yet."

    category_priority = (
        "People You May Know",
        "Professionals in Your Extended Network",
        "Professionals in Your Industry",
        "Shared Organization Connections",
        "Professionals With Similar Interests",
        "Similar Professionals",
    )
    ordered_categories = tuple(
        category for category in category_priority if category in categories
    )
    return NetworkScoringResult(
        score=score,
        explanation=explanation,
        categories=ordered_categories,
        signal_scores=available,
    )
