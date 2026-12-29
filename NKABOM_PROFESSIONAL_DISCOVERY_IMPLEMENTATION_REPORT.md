# Nkabom Professional Discovery Implementation Report

## 1. Architecture introduced

Professional discovery is centralized in `app/recommendations/`:

- `scoring.py` owns normalized signal weights, signal normalization, weighted scoring, and explanations.
- `services.py` owns candidate retrieval, eligibility, relationship batching, privacy-aware signal extraction, deterministic ranking, pagination, and serialization.
- `routes.py` exposes the authenticated `/api/v1/recommendations/professionals` endpoint.
- `__init__.py` registers the recommendations blueprint with the existing Flask application.

The service is reusable from Flask routes and API handlers. It does not create tables or change the database schema.

## 2. Files created

- `app/recommendations/__init__.py`
- `app/recommendations/scoring.py`
- `app/recommendations/services.py`
- `app/recommendations/routes.py`
- `tests/test_recommendations.py`
- `NKABOM_PROFESSIONAL_DISCOVERY_IMPLEMENTATION_REPORT.md`

## 3. Files modified

- `app/__init__.py`: registered the recommendations blueprint.
- `app/config.py`: added configurable default professional-discovery weights.
- `app/feed/routes.py`: replaced the basic professional sidebar query with the centralized recommendation service.
- `app/profiles/routes.py`: replaced basic public-profile similar-professional ordering with the centralized service.
- `app/templates/feed/index.html`: renders each professional recommendation explanation.
- `app/templates/profiles/profile.html`: renders recommendation explanations consistently in relevant suggestion cards.

## 4. Scoring formula

The default weights are centralized in `PROFESSIONAL_DISCOVERY_WEIGHTS` and `scoring.py`:

| Signal | Weight |
|---|---:|
| Shared professional skills | 30% |
| Shared professional interests | 20% |
| Same industry | 15% |
| Mutual connections | 15% |
| Relevant professional experience | 10% |
| Visible matching location | 5% |
| Candidate profile completeness | 5% |

The final score is the sum of available normalized signal scores multiplied by normalized weights. Missing signals are not negative. Weights normalize to 1.0, so partial override mappings remain valid.

Normalization used:

- Skills/interests/experience: Jaccard overlap of normalized, deduplicated labels or terms.
- Industry: exact match or unavailable.
- Mutual connections: capped at five discoverable mutual connections.
- Location: 100% locality, 75% district, 50% region, 25% country, or no match.
- Completeness: proportion of available public profile evidence fields.

Ranking is deterministic: descending score, descending profile update timestamp, then ascending user ID.

## 5. Eligibility and exclusion rules

Candidates must have:

- A public professional profile.
- An active account.
- A verified email.
- No suspended account.

Recommendations exclude:

- The current or reference profile itself.
- Blocked users in either direction.
- Existing accepted connections.
- Pending connection requests.
- Already-followed users in follow-recommendation mode.

Duplicate user IDs are removed before scoring. Private or hidden skills, employment details, and location fields are not used or returned. Mutual connections are counted only through public, active, verified, unsuspended profiles with no blocking relationship.

## 6. Recommendation explanation logic

Explanations are generated only from scoring evidence. Examples include:

- Number of shared visible skills.
- Number of shared professional interests.
- Same industry.
- Number of discoverable mutual connections.
- Related employment title terms.
- Publicly visible matching location.
- Detailed public profile completeness.

The renderer limits output to the strongest evidence and uses a cold-start fallback: “No close profile match is available yet; explore this public professional.”

## 7. API changes

Added:

`GET /api/v1/recommendations/professionals`

Authentication:

- Requires a Flask-Login authenticated user.
- Uses the existing `/api/v1/` JSON error and pagination conventions.

Query parameters:

- `page`, default `1`.
- `per_page`, default `20`, maximum `50`.

The response contains a `recommendations` list and pagination metadata. Each item contains user ID, name, headline, public location, profile/photo URLs, and explanation. Internal score values are not returned.

## 8. Frontend integration

The existing feed sidebar and profile suggestion cards now call the centralized service.

- Feed sidebar: first four ranked professionals.
- Public profile and owner profile context: first three ranked professionals.
- Existing cards retain their layout and add a short explanation line.
- Existing connect/follow behavior and routes are unchanged.

No unrelated page redesign was performed.

## 9. Tests and results

Created `tests/test_recommendations.py` with 19 focused tests covering:

- Skill, interest, industry, mutual, experience, location, and completeness signals.
- Default weight and override normalization.
- Incomplete and cold-start profiles.
- Private, inactive, unverified, suspended, blocked, connected, pending, and followed exclusions.
- Hidden-profile privacy.
- Duplicate prevention.
- Deterministic ranking.
- Pagination and invalid pagination.
- API authentication and serialization.
- Feed/profile rendering.
- Bounded query-count growth.

Verification:

- `python -m unittest discover -s tests -p test_recommendations.py -v`
- Result: **19 tests passed**
- `python -m compileall -q app tests`
- Result: **passed**

## 10. Performance observations

The implementation:

- Queries a bounded 250 matching candidate pool plus a bounded fallback pool.
- Applies account, verification, suspension, profile visibility, block, connection, pending-request, and follow eligibility in SQL.
- Batches candidate profiles and associated signal queries.
- Fetches mutual-connection counts in batched SQL.
- Uses bounded API/page sizes and offset pagination.
- Does not load the full population or create per-candidate database queries.
- Does not introduce caching or a schema change.

The tests verify a small bounded statement count when candidate population grows. Production PostgreSQL query plans and real data-volume benchmarks remain outstanding.

## 11. Outstanding issues

- No live production database query-plan measurements were performed.
- No deployment/browser screenshot verification was performed.
- The profile template has existing page variants and should receive a final visual/browser check.
- Search/discovery page is still the explicit filter page and may adopt the service in a future separate integration.
- Feed ranking, career matching, and engagement intelligence were not implemented.
