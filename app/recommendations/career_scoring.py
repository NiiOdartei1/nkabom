import re
from dataclasses import dataclass
from typing import Mapping

from app.recommendations.core import normalize_weights, rank_explanations


DEFAULT_CAREER_WEIGHTS = {
    "required_skills": 35.0,
    "experience": 20.0,
    "industry": 15.0,
    "preferences": 10.0,
    "location": 10.0,
    "education_certifications": 5.0,
    "interests": 5.0,
}

_LOW_QUALITY_TERMS = {
    "a", "an", "and", "for", "from", "in", "of", "the", "to", "with", "or",
    "job", "role", "work", "professional", "team", "candidate", "required",
}


@dataclass(frozen=True)
class CareerJobSignals:
    required_skill_names: frozenset[str]
    industry_id: int | None
    min_experience_years: int | None
    max_experience_years: int | None
    employment_type: str | None
    work_arrangement: str | None
    country_code: str | None
    region_id: int | None
    district_id: int | None
    locality_id: int | None
    text_terms: frozenset[str]
    title: str | None = None
    location_names: frozenset[str] = frozenset()


@dataclass(frozen=True)
class CareerCandidateSignals:
    skill_names: frozenset[str] | None
    years_experience: float | None
    experience_terms: frozenset[str] | None
    industry_id: int | None
    preferences: frozenset[str]
    country_code: str | None
    region_id: int | None
    district_id: int | None
    locality_id: int | None
    education_terms: frozenset[str] | None
    interest_names: frozenset[str]
    open_to_work_titles: frozenset[str] = frozenset()
    open_to_work_locations: frozenset[str] = frozenset()
    open_to_work_employment_types: frozenset[str] = frozenset()
    open_to_work_workplaces: frozenset[str] = frozenset()


@dataclass(frozen=True)
class CareerScoringResult:
    score: float
    explanation: str
    signal_scores: Mapping[str, float]


def normalize_name(value):
    if not isinstance(value, str):
        return None
    normalized = " ".join(value.casefold().split())
    if normalized in {"", "-", "n/a", "na", "none", "not specified", "unknown"}:
        return None
    return normalized


def text_terms(value):
    if not isinstance(value, str):
        return frozenset()
    return frozenset(
        term
        for term in re.findall(r"[a-z0-9]+", value.casefold())
        if len(term) > 2 and term not in _LOW_QUALITY_TERMS
    )


def normalize_career_weights(weights=None):
    return normalize_weights(
        weights,
        DEFAULT_CAREER_WEIGHTS,
        label="career",
    )


def _jaccard(first, second):
    if not first or not second:
        return None
    return len(first & second) / len(first | second)


def _range_score(years, minimum, maximum):
    if years is None:
        return None
    if minimum is None and maximum is None:
        return None
    minimum = minimum if minimum is not None else 0
    maximum = maximum if maximum is not None else minimum + 80
    if minimum <= years <= maximum:
        return 1.0
    if years < minimum:
        return max(0.0, 1.0 - (minimum - years) / max(minimum, 1))
    return max(0.0, 1.0 - (years - maximum) / max(maximum, 1))


def _location_score(candidate, job):
    job_values = (
        job.locality_id,
        job.district_id,
        job.region_id,
        job.country_code,
    )
    candidate_values = (
        candidate.locality_id,
        candidate.district_id,
        candidate.region_id,
        candidate.country_code,
    )
    if not any(job_values) or not any(candidate_values):
        return None
    if job.locality_id is not None and candidate.locality_id == job.locality_id:
        return 1.0
    if job.district_id is not None and candidate.district_id == job.district_id:
        return 0.75
    if job.region_id is not None and candidate.region_id == job.region_id:
        return 0.5
    if (
        job.country_code
        and candidate.country_code
        and job.country_code.casefold() == candidate.country_code.casefold()
    ):
        return 0.25
    return 0.0


def _label_match(preferences, labels):
    normalized_preferences = {
        value for item in preferences if (value := normalize_name(item)) is not None
    }
    normalized_labels = {
        value for item in labels if (value := normalize_name(item)) is not None
    }
    if not normalized_preferences or not normalized_labels:
        return None
    return float(
        any(
            preference in label or label in preference
            for preference in normalized_preferences
            for label in normalized_labels
        )
    )


def score_career_match(job, candidate, *, weights=None):
    weights = normalize_career_weights(weights)
    skill_overlap = (
        _jaccard(candidate.skill_names, job.required_skill_names)
        if candidate.skill_names is not None
        else None
    )

    range_score = _range_score(
        candidate.years_experience,
        job.min_experience_years,
        job.max_experience_years,
    )
    title_overlap = _jaccard(candidate.experience_terms, job.text_terms)
    if range_score is not None or title_overlap is not None:
        components = []
        if range_score is not None:
            components.append(range_score)
        if title_overlap is not None:
            components.append(title_overlap)
        experience_score = sum(components) / len(components)
    else:
        experience_score = None

    industry_score = (
        float(candidate.industry_id == job.industry_id)
        if candidate.industry_id is not None and job.industry_id is not None
        else None
    )

    preference_scores = []
    if job.employment_type and candidate.preferences:
        preference_scores.append(
            float(job.employment_type in candidate.preferences)
        )
    if job.work_arrangement and candidate.preferences:
        preference_scores.append(
            float(job.work_arrangement in candidate.preferences or
                  (job.work_arrangement == "remote" and "remote" in candidate.preferences))
        )
    if job.employment_type and candidate.open_to_work_employment_types:
        preference_scores.append(
            float(job.employment_type in candidate.open_to_work_employment_types)
        )
    if job.work_arrangement and candidate.open_to_work_workplaces:
        preference_scores.append(
            float(job.work_arrangement in candidate.open_to_work_workplaces)
        )
    title_match = _label_match(
        candidate.open_to_work_titles,
        {job.title} if job.title else set(),
    )
    if title_match is not None:
        preference_scores.append(title_match)
    location_match = _label_match(
        candidate.open_to_work_locations,
        job.location_names,
    )
    if location_match is not None:
        preference_scores.append(location_match)
    preference_score = (
        sum(preference_scores) / len(preference_scores)
        if preference_scores
        else None
    )

    location_score = _location_score(candidate, job)

    education_score = _jaccard(
        candidate.education_terms,
        job.text_terms,
    )
    interest_score = _jaccard(candidate.interest_names, job.text_terms)

    raw_scores = {
        "required_skills": skill_overlap,
        "experience": experience_score,
        "industry": industry_score,
        "preferences": preference_score,
        "location": location_score,
        "education_certifications": education_score,
        "interests": interest_score,
    }

    available = {
        signal: value
        for signal, value in raw_scores.items()
        if value is not None
    }
    available_total = sum(weights[signal] for signal in available)
    if available_total <= 0:
        renormalized = {signal: 0.0 for signal in weights}
    else:
        renormalized = {
            signal: weights[signal] / available_total
            for signal in available
        }
    score = sum(
        renormalized.get(signal, 0.0) * value
        for signal, value in available.items()
    )

    reasons = []
    if skill_overlap is not None:
        overlap_count = len(
            candidate.skill_names & job.required_skill_names
        ) if candidate.skill_names is not None else 0
        if overlap_count:
            reasons.append((renormalized["required_skills"], f"Matches {overlap_count} required skill{'s' if overlap_count != 1 else ''}."))
    if range_score is not None and range_score >= 0.75:
        reasons.append((renormalized["experience"], "Your experience is within the requested range."))
    elif experience_score is not None and experience_score >= 0.5:
        reasons.append((renormalized["experience"], "Your experience appears relevant to this role."))
    if industry_score == 1.0:
        reasons.append((renormalized["industry"], "Relevant to your professional industry."))
    if preference_score is not None and preference_score >= 0.5:
        reason = (
            "Matches your Open to Work preferences."
            if candidate.open_to_work_titles
            or candidate.open_to_work_locations
            or candidate.open_to_work_employment_types
            or candidate.open_to_work_workplaces
            else "Matches your preferred employment arrangements."
        )
        reasons.append((renormalized["preferences"], reason))
    if location_score is not None and location_score >= 0.5:
        reasons.append((renormalized["location"], "Matches your publicly visible location."))
    if education_score is not None and education_score >= 0.25:
        reasons.append((renormalized["education_certifications"], "Your education or certifications relate to the role."))
    if interest_score is not None and interest_score >= 0.25:
        reasons.append((renormalized["interests"], "Shares professional interests relevant to the role."))

    explanation = rank_explanations(reasons, 3)
    if not explanation:
        explanation = "No strong career match signal is available yet."
    return CareerScoringResult(
        score=score,
        explanation=explanation,
        signal_scores=available,
    )
