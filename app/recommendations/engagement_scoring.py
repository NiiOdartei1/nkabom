from math import isfinite


ENGAGEMENT_SCORE_WEIGHTS = {
    "reactions": 0.20,
    "comments": 0.30,
    "reposts": 0.20,
    "unique_users": 0.30,
}

ENGAGEMENT_SCORE_CAPS = {
    "reactions": 50.0,
    "comments": 30.0,
    "reposts": 20.0,
    "unique_users": 50.0,
}
OLDER_POST_MULTIPLIER = 0.9


def score_engagement(
    *,
    reactions=0,
    comments=0,
    reposts=0,
    unique_users=0,
    is_recent=False,
):
    values = {
        "reactions": reactions,
        "comments": comments,
        "reposts": reposts,
        "unique_users": unique_users,
    }
    for metric, value in values.items():
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not isfinite(value)
            or value < 0
        ):
            raise ValueError(f"{metric} must be a finite non-negative number.")

    engagement_score = sum(
        ENGAGEMENT_SCORE_WEIGHTS[metric]
        * min(value / ENGAGEMENT_SCORE_CAPS[metric], 1.0)
        for metric, value in values.items()
    )
    return engagement_score * (1.0 if is_recent else OLDER_POST_MULTIPLIER)
