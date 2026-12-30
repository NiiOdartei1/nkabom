# Nkabom Career Matching Implementation Report

## 1. Architecture implemented

The Career Matching Engine is implemented as reusable modules under `app/recommendations/`:

- `career_scoring.py`: configurable weights, normalized skill/text terms, career scoring, and evidence explanations.
- `career_services.py`: bounded job/candidate retrieval, privacy-aware profile signal extraction, saved/applied state, and deterministic ranking.
- `career_routes.py`: authenticated JSON endpoints for job recommendations and recruiter candidate recommendations.

The engine uses the existing Flask blueprints, SQLAlchemy models, organization membership authorization, and JSON error conventions.

No database table or migration was created.

## 2. Files created

- `app/recommendations/career_scoring.py`
- `app/recommendations/career_services.py`
- `app/recommendations/career_routes.py`
- `tests/test_career_matching.py`
- `NKABOM_CAREER_MATCHING_IMPLEMENTATION_REPORT.md`

## 3. Files modified

- `app/recommendations/__init__.py`: imports the career API routes.
- `app/config.py`: adds configurable career-matching weights.
- `app/jobs/routes.py`: adds ranked job recommendations to the job-directory context.
- `app/applications/routes.py`: adds ranked public-profile candidates to authorized employer application pages.
- `app/templates/jobs/index.html`: adds a responsive “Recommended for you” section.
- `app/templates/jobs/applications/employer_list.html`: adds recruiter candidate suggestions.
- `app/static/css/jobs_directory.css`: styles the recommended-job cards responsively.
- `app/static/css/organization_applications.css`: styles recruiter candidate suggestions responsively.

## 4. Scoring methodology and weights

Default weights:

| Signal | Weight |
|---|---:|
| Required skill alignment | 35% |
| Relevant experience | 20% |
| Industry alignment | 15% |
| Employment/work-arrangement preference alignment | 10% |
| Location alignment | 10% |
| Education and certification alignment | 5% |
| Professional interest alignment | 5% |

The engine:

- Normalizes skill and text terms to lowercase, deduplicated values.
- Uses Jaccard overlap for skill and text-based alignment.
- Calculates experience range fit when job bounds are available.
- Combines experience-range fit with normalized employment-title relevance.
- Uses exact industry alignment.
- Matches employment type and remote/work-arrangement preferences.
- Uses locality, district, region, and country specificity for public location matches.
- Uses public education, field-of-study, qualification, and certification terms only when their corresponding profile flags permit it.
- Renormalizes available signal weights so missing data does not create an artificial penalty.

Ranking is deterministic: descending career match score, then ID ascending for ties.

## 5. API endpoints

### Job recommendations

`GET /api/v1/recommendations/jobs`

- Requires authentication.
- Supports bounded `page` and `per_page` parameters.
- Maximum page size: 50.
- Includes explanation, job link, saved state, and application status.
- Does not return an internal numerical score.

### Recruiter candidate recommendations

`GET /api/v1/recommendations/jobs/<job_id>/candidates`

- Requires authentication.
- Calls `get_managed_job`, so the job must exist and the user must belong to the organization with an owner, admin, or recruiter role.
- Supports bounded pagination.
- Returns only public, non-sensitive candidate summary fields and evidence explanations.

## 6. Privacy and authorization safeguards

Job recommendations:

- Include only published jobs.
- Exclude jobs whose application deadline passed.
- Exclude private organizations.
- Preserve saved jobs and already-applied jobs in the recommendation pool.
- Return an application status only for the requesting user's own application.

Candidate recommendations:

- Include only public professional profiles.
- Exclude inactive, unverified, and suspended users.
- Exclude users blocked in either direction.
- Exclude the recruiter themselves.
- Respect `show_skills`, `show_employment`, `show_location`, `show_education`, and `show_certifications`.
- Do not serialize cover letters, documents, application notes, internal status history, private profile fields, or messages.
- Use existing organization membership and recruiter-role authorization.

## 7. Frontend integration

The chronological job listing remains unchanged. An authenticated job-directory user can additionally see a compact “Recommended for you” section above the existing results.

Authorized job-management application pages now show a compact responsive “Suggested candidates” section based on public profile matches. It does not replace the applications list or application-status controls.

Existing saved-job, apply, job-filter, pagination, and recruiter status workflows remain intact.

## 8. Tests executed and actual results

Created 14 focused career-matching tests covering:

- Strong and weak skill overlap.
- Partial skill matches.
- Experience range and relevant experience.
- Industry alignment.
- Employment and work-arrangement preferences.
- Missing and cold-start profile information.
- Closed, expired, draft, and published jobs.
- Saved and applied jobs.
- Private and blocked profiles.
- Inactive and suspended users.
- Hidden candidate fields.
- Recruiter authorization and organization ownership.
- Deterministic ranking.
- Pagination and API serialization.
- Bounded query-count growth.

Executed:

- `python -m unittest discover -s tests -p 'test_career_matching.py' -v`
- 14 tests passed.
- `python -m unittest discover -s tests -v`
- 33 tests passed.
- `python -m compileall -q app tests`
- Compilation passed.
- In-memory Flask app route registration:
  - `recommendations.api_recommended_jobs`: registered.
  - `recommendations.api_recommended_candidates`: registered.

## 9. Performance considerations

The implementation:

- Bounded public job retrieval to 250 jobs.
- Bounded public candidate retrieval to 250 profiles.
- Uses eager loading for candidate profile relationships and job organization/skill relationships.
- Avoids one database query per candidate for skills, interests, preferences, employment, education, and certifications.
- Separates SQL/profile retrieval from pure scoring calculations.
- Uses one relationship-presence query for saved/applied job flags.
- Adds no caching.

Local bounded-query tests passed. Production PostgreSQL query plans, live latency, and high-volume SQL behavior still require deployment measurement.

## 10. Schema changes

No database tables, columns, indexes, or migrations were created or modified.

The implementation uses existing:

- Professional profiles and visibility flags.
- Skills and interests.
- Employment preferences and history.
- Education and certifications.
- Job skills and experience ranges.
- Saved jobs and applications.
- Organization memberships and recruiter roles.
- Block relationships.

## 11. Outstanding deployment or manual verification

The following require deployment or browser access:

- PostgreSQL query plans and production latency.
- Live deployment route/authentication behavior.
- Desktop, tablet, and mobile rendering of recommended-job cards.
- Desktop/tablet/mobile rendering of recruiter candidate cards.
- Real CSRF and session-cookie behavior for save, apply, and recruiter actions.
- Migration compatibility remains subject to the repository’s existing two-head migration graph; no migration merge was performed.
