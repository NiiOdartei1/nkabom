# Nkabom Algorithm Readiness Audit

**Scope:** Read-only assessment of the repository as inspected on 2026-12-28. This is an architecture and implementation audit, not a production-data or load-test assessment. No application code, database schema, dependencies, or existing behavior were changed.

## A. Executive Summary

Nkabom has useful structured inputs and operational records for future recommendation features: professional profiles, skills, interests, work and education histories, network relationships, public posts and their interactions, organizations, jobs, saved jobs, and applications. Privacy and authorization rules are implemented in several of the paths that would supply candidates to recommendations.

However, the repository does **not** contain a dedicated recommendation or ranking subsystem. Existing suggestions are small, deterministic SQL queries based on shared skills, industry, region, and profile update time. The feed is chronological. People and job search are paginated filters, not personalized matching. Engagement counts are computed for displayed posts, but there is no trend analysis, notification-priority model, impression/click telemetry, or algorithmic spam detection.

**Overall readiness: PARTIALLY READY.** A first, bounded, explainable people-discovery feature can be built from existing data without a schema change. Personalized feed ranking and engagement intelligence are less ready because the platform does not record exposure or consumption signals. Career matching has a meaningful foundation but lacks several candidate preferences and a scoring layer.

### Headline engine classifications

| Engine | Classification | Short finding |
|---|---|---|
| A. Discovery | **BASIC IMPLEMENTATION** | Rule-ordered professional, organization, and job suggestions exist; they are not a shared or personalized engine. |
| B. Feed intelligence | **BASIC IMPLEMENTATION** | The feed is a visibility-filtered chronological timeline with engagement summaries, not a ranked feed. |
| C. Career matching | **BASIC IMPLEMENTATION** | Job and candidate data support filters; no candidate/job match score or recommendation flow was found. |
| D. Networking intelligence | **BASIC IMPLEMENTATION** | Mutual connections and simple similarity suggestions exist; no graph or complementary-skill ranking exists. |
| E. Engagement intelligence | **BASIC IMPLEMENTATION** | Interaction records and per-post counts exist; trend, velocity, topic, and manipulation analysis do not. |

## B. Existing Implementations

The following are relevant operational implementations, not claims that a full intelligence engine exists.

| Feature | Location and implementation | Operational status and evidence |
|---|---|---|
| Professional search | [`app/search/services.py`](app/search/services.py), `search_people`; [`app/search/routes.py`](app/search/routes.py), `/search/people` and `/api/v1/search/people` | Operational filter search for name, headline, skill, industry, and location. Results are paginated and ordered by name and ID. Search terms use substring `ILIKE`; no personalized ordering or search-history logging is present. |
| Similar professionals on profile pages | [`app/profiles/routes.py`](app/profiles/routes.py), `_profile_page_context` | Operational, limited to three public, active, verified, unsuspended profiles. When allowed by the viewed profile's skill/location display settings, SQL ordering favors shared skills, then same industry and region, then recent profile update. For an owner viewing their own profile, connected and pending users are excluded; blocks are excluded for authenticated viewers. This is rule ordering, not a scored recommender. |
| Feed sidebar suggestions | [`app/feed/routes.py`](app/feed/routes.py), `_feed_sidebar_context` | Operational, limited professional suggestions ordered by industry, region, and profile update; jobs ordered by industry, region, and creation time; public organizations ordered by update time. It excludes blocked, connected, pending, self, inactive, unverified, suspended, or private-profile people where applicable. Professional suggestions do not exclude already-followed people. Job suggestions do not personalize on skills, employment preferences, saved jobs, or applications. |
| Mutual connections | [`app/profiles/routes.py`](app/profiles/routes.py), `_profile_page_context`; [`app/network/services.py`](app/network/services.py) | Operational relationship data and a profile-page mutual-connection list. The profile page intersects both users' connection-ID sets, then limits displayed mutual profiles to three public, active, verified, unblocked users. This is relationship display, not a general connection-recommendation ranking service. |
| Feed timeline | [`app/feed/services.py`](app/feed/services.py), `_timeline_union` and `list_feed`; [`app/feed/routes.py`](app/feed/routes.py) | Operational post/repost timeline with visibility and account checks, reverse chronological ordering, bounded page size, and `LIMIT/OFFSET` pagination. No engagement, relationship, interest, author, or freshness score changes the order. |
| Feed engagement summaries | [`app/feed/services.py`](app/feed/services.py), `_batch_post_counts` and `_post_summary` | Operational reaction, comment, repost, and viewer-interaction summaries for feed items. Counts are aggregated for the current page; they are not a time-windowed trending calculation or stored ranking feature. |
| Feed interactions and moderation | [`app/feed/services.py`](app/feed/services.py); [`app/models/feed/__init__.py`](app/models/feed/__init__.py) | Reactions, threaded comments, reposts, reports, moderation state/actions, and timestamps are implemented. Creation/removal paths record selected events and apply rate limits. No detected spam score or artificial-engagement analysis was found. |
| Job search and public job listing | [`app/jobs/services.py`](app/jobs/services.py), `search_jobs`; [`app/jobs/routes.py`](app/jobs/routes.py) | Operational, paginated filters for keywords, employer, employment type, work arrangement, industry, geography, salary visibility/range, skills, and deadline. Results are ordered by publication time and ID; this is not candidate-job scoring. |
| Application processing | [`app/applications/services.py`](app/applications/services.py); [`app/models/recruitment/__init__.py`](app/models/recruitment/__init__.py) | Operational submission, withdrawal, recruiter status transitions, status history, documents, and authorization. Applications provide a useful career signal, but no matching or ranking consumes it. Access to recruiter-side applications is membership/role controlled. |
| Profile data and visibility | [`app/profiles/services.py`](app/profiles/services.py), `get_public_profile` and `serialize_profile`; [`app/models/professional/__init__.py`](app/models/professional/__init__.py) | Operational profile management includes show/hide controls for location, phone, skills, employment, education, certifications, and projects. Public profile lookup requires a public profile and an active, verified, unsuspended user. Owner serialization can include private profile fields. |
| Network relationships | [`app/network/services.py`](app/network/services.py); [`app/models/networking/__init__.py`](app/models/networking/__init__.py) | Operational connections, requests, follows, and blocks. These can support graph and affinity signals. Existing records are not consumed by a general recommendation scorer. |
| Organization search/suggestions | [`app/companies/services.py`](app/companies/services.py), `search_public_organizations`; [`app/profiles/routes.py`](app/profiles/routes.py) | Public organization filtering and profile-page industry/region ordering exist. Feed organization discovery is recency-based. Neither provides personalized organization scoring. |
| Notifications | [`app/services/notification_service.py`](app/services/notification_service.py); [`app/models/notifications/__init__.py`](app/models/notifications/__init__.py) | Notification categories, preferences, unread counts, safe link handling, and recent-first listing are implemented. No priority prediction or recommendation-quality feedback was found. |
| Activity and rate limiting | [`app/services/activity_service.py`](app/services/activity_service.py); [`app/models/security/__init__.py`](app/models/security/__init__.py) | `record_activity` stores selected account actions with a timestamp and optional details. `RateLimitBucket` is operational abuse throttling and is pruned for old windows. These are not impression/search telemetry or an analytics pipeline. |
| Administrative moderation | [`app/admin/`](app/admin/); [`app/models/feed/__init__.py`](app/models/feed/__init__.py) | Administrative and content-report/moderation capabilities are present. They support operational review, but do not implement automated spam, manipulation, or relevance classification. |

## C. Five Intelligence Engine Assessment

### Engine A — Nkabom Discovery Engine: BASIC IMPLEMENTATION

**Present signals:** public profile attributes; visible skills; industry; displayable region; professional interests; connection/follow/block state; profile update time; public organization industry/location; public job industry/location.

**Actual behavior:** profile pages suggest up to three professionals using shared-skill, industry, and region ordering when the relevant fields are visible. The feed sidebar separately suggests people by industry/region/update time, jobs by industry/region/creation time, and organizations by recency. Search is explicit filtering and alphabetical ordering. These pathways have different eligibility and ordering logic; no common recommendation service, scores, deduplication policy, feedback loop, or explanation contract was found.

**Not found:** post recommendations, industry communities, topic/community membership, similar-interest ranking, opportunity ranking based on candidate skills/preferences, or a recommendation endpoint/service. The ORM table inventory contains no community or saved-post table.

### Engine B — Nkabom Feed Intelligence: BASIC IMPLEMENTATION

**Actual ordering:** `list_feed` orders timeline entries by `created_at` descending, then kind and ID. The query combines posts/reposts and applies existing audience, moderation, account, block, and relationship visibility conditions. The viewer's interaction state and engagement totals are materialized for each returned page, but do not affect ordering.

**Pagination/performance:** page size is clamped to 50, with a total count and offset pagination. Counts for reactions, comments, reposts, and viewer state are batched by page post IDs. Posts, reposts, and reposters are also fetched in batches. However, per-item summary access to author/profile/media relationships may lazy-load records; inspect/measure this path before high-volume ranking work. The union count and deep offsets can become increasingly expensive at scale. There is no feed impression, click, dwell, hide/dismiss, or exposure record from which to learn whether an item was seen or useful.

**Manipulation/repetition:** rate limits, reports, moderation state, and unique interaction constraints offer some baseline protection. The feed has no ranking to manipulate yet, but it also has no ranking-level caps, duplicate/repeat suppression, velocity checks, coordinated-engagement detection, or creator-diversity policy.

### Engine C — Nkabom Career Matching Engine: BASIC IMPLEMENTATION

**Available job data:** industry, required skills, minimum/maximum experience years, text qualifications/responsibilities, employment type, work arrangement, location, salary bounds and salary visibility, application deadline, publication/status, organization, and required documents.

**Available candidate data:** skills with proficiency/years, industry, location, interests, availability, employment-type preferences, employment history, education, certifications, projects, and language proficiency. Applications, saved jobs, and their timestamps/statuses are also recorded.

**Actual behavior:** `search_jobs` applies explicit user-provided filters and sorts newest published first. A feed sidebar performs a very small industry/region ordering. No matching score, candidate profile-to-job scoring, candidate-side recommended jobs, recruiter-side candidate ranking, experience/qualification parser, or application outcome analysis was found.

**Gaps:** no explicit candidate seniority level, salary expectation, preferred geography/commute radius, or explicit work-arrangement preference was identified in candidate preferences. Education and career history exist, but their text/credentials do not map to structured job qualification levels. An application or saved job is an action signal, not proof of fit or success; status history should not be used without access policy and outcome-quality review.

### Engine D — Nkabom Networking Intelligence: BASIC IMPLEMENTATION

Connections, pending requests, follows, blocks, and mutual-connection display are implemented. People search can filter public profiles and visible skills/location. Similar-professional suggestions reuse shared skill, industry, and region comparisons.

There is no general graph traversal or score for two-hop connections, complementary skills, common interests, shared employment/education, organization colleagues, mentor potential, or collaboration fit. No dedicated service unifies these signals. Existing profile-page mutual-connection calculation loads both full connection sets into Python before intersection, which can become memory- and query-costly for high-degree accounts.

### Engine E — Nkabom Engagement Intelligence: BASIC IMPLEMENTATION

Reaction, comment, repost, report, notification, and application records have timestamps. The feed computes current per-post reaction/comment/repost counts, and selected actions are recorded as `ActivityAuditEvent`s. This makes basic interaction state measurable.

No rolling-window trend/velocity calculations, topic extraction or taxonomy from conversations, meaningful-discussion scoring, notification prioritization, impression normalization, anomaly detection, or automated spam/artificial-engagement scoring was found. Interaction counts alone are biased by item age and exposure; raw counts are not evidence of trend or quality. Message contents and application materials are private workflow data, not general recommendation signals.

## D. Database Readiness

### Relevant existing ORM tables

The ORM metadata import succeeds and declares 56 tables. Relevant groups include:

- **Identity/security:** `users`, `administrators`, `activity_audit_events`, `auth_audit_events`, `auth_login_attempts`, `rate_limit_buckets`, `user_email_verification_states`, `email_verification_tokens`, `password_reset_tokens`, `mobile_sessions`.
- **Professional profiles:** `professional_profiles`, `professional_industries`, `professional_skills`, `profile_skills`, `professional_interests`, `profile_interests`, `employment_preferences`, `employment_history`, `education_history`, `professional_certifications`, `professional_projects`, `professional_languages`, `profile_languages`, `ghana_regions`, `ghana_districts`, `ghana_localities`.
- **Network/feed:** `connections`, `connection_requests`, `followings`, `user_blocks`, `feed_posts`, `feed_post_media`, `feed_post_reactions`, `feed_comments`, `feed_reposts`, `content_reports`, `feed_moderation_actions`.
- **Organizations/career:** `organizations`, `organization_memberships`, `jobs`, `job_skills`, `job_required_documents`, `saved_jobs`, `job_applications`, `application_documents`, `application_notes`, `application_status_history`.
- **Messaging/notifications/email:** `conversations`, `conversation_participants`, `messages`, `message_hides`, `notifications`, `notification_preferences`, `email_outbox`, `email_infrastructure_settings`, `email_verification_policies`.

Event-like records generally have timestamps, but profile/reference and association tables are not themselves behavioral event logs. No standalone search-event, feed-impression, click/dwell, recommendation-feedback, or saved-post model/table was found.

### Useful data and gaps

- **Profiles:** structured skill/industry/location and experience/education data enable transparent first-pass filters and rules. Most of it is optional; profile completeness varies. Skills and interests are normalized by case-folded names, but no synonym/alias or quality-control layer was found.
- **Network:** directional follows and normalized connection pairs support mutuals and graph signals. Blocks are explicit and must remain hard exclusions.
- **Content:** posts and interactions have foreign keys and timestamps; post audience and moderation state support eligibility filtering. The platform records actions, not exposures, so popularity cannot be normalized for how often a post was shown.
- **Jobs:** required skills and experience bounds are structured; qualifications and responsibilities are free text. `SavedJob` and `JobApplication` offer interest/outcome events but must be interpreted cautiously.
- **Search:** the `search_people` route rate-limits requests but does not store query text or search result engagement.
- **Privacy:** profile display flags, profile visibility, post audience, organization visibility, membership roles, blocks, and account status are relevant policy inputs. A recommendation must reuse the same eligibility checks as the destination route, not just match database fields.

### Existing index evidence and likely future review

Migrations define useful indexes for feed audience/moderation/time and author/time; comment post/parent/time; reaction post/time; repost original/time and user/time; connection endpoint IDs; following direction/time; profile skills by profile/featured; and job status/deadline/created, organization/status/created, industry, region/district, and title.

Before scaling recommendation queries, benchmark actual PostgreSQL plans and data distributions. Candidate indexes to evaluate—not blindly add—include reverse lookup paths on profile/job skill associations, job publication ordering and common status/deadline filters, application queries by job/status or applicant/time, and any newly introduced event-consumption query. Several search paths use leading-wildcard `ILIKE`, which ordinary B-tree indexes generally cannot accelerate; consider database-appropriate text search only after measuring the real workload. Do not create indexes without query plans and migration review.

## E. Performance and Scalability

1. **Potential per-item relationship loads:** `list_feed` batches core records and counts but does not visibly eager-load all relationships used by `_post_summary`; author/profile/media access can result in additional queries per item. Confirm with SQL query instrumentation and use eager loading or an explicit projection if measurements show an N+1.
2. **Feed count and offset cost:** a full timeline-union count is performed for page totals; deep `OFFSET` pagination can scan/discard many rows. Consider keyset pagination and an explicit total-count UX decision if measurements show this is a bottleneck.
3. **Mutual connection materialization:** profile context loads all connection rows for viewer and target into Python sets, intersects them, then queries matching public profiles. Use a database-side intersection/count query if degree or latency warrants it.
4. **Unindexed substring search:** people and job keyword/skill searches use `%term%` matching over multiple text fields. Query cost will grow with records; evaluate full-text or trigram search appropriate to PostgreSQL, preserving privacy filters and pagination.
5. **No ranking cache or shared calculation layer:** recommendations are recalculated inline on separate routes. This avoids stale cache invalidation today, but future rankings should have one reusable, bounded service and only add caching after measuring. Cache keys must include viewer context and policy/visibility changes.
6. **Pagination exists but does not imply recommendation efficiency:** people, jobs, comments, and applications have bounded page sizes; do not score all records in Python before pagination. Candidate retrieval, filtering, scoring, and deterministic tie-breaking should be done in efficient bounded queries or batch stages.
7. **No workload evidence:** repository inspection does not establish production row counts, query latency, database plans, or actual N+1 counts. Load testing and `EXPLAIN (ANALYZE, BUFFERS)` against representative, non-sensitive data are required before promising scale.

## F. Missing Algorithms

1. **Discovery candidate ranker:** a stable, explainable ranking over eligible public professionals using user-visible shared skills, industry, region, interests, and optionally mutual connections; exclude self, blocked, already-connected, pending, and optionally already-followed users.
2. **Organization and opportunity rankers:** relevance based on explicit professional signals and public eligibility, with exclusion/deduplication of expired, closed, already saved, or already applied opportunities where appropriate.
3. **Feed ranking:** combine relationship relevance, explicit interests, freshness, content quality signals, and diversity only after exposure data and moderation rules exist; retain a chronological fallback.
4. **Career matching:** structured candidate/job feature comparison, transparent qualification/experience fit, explicit preference capture, and separate job-seeker/employer views with application privacy controls.
5. **Networking ranking:** shared graph, common interests, complementary skill and career-background signals, with block/visibility/connection-state enforcement and no sensitive-trait inference.
6. **Engagement analytics:** time-windowed unique-user counts and rate/velocity measures; topic aggregation only with an appropriate taxonomy/privacy policy; notification prioritization from permitted events.
7. **Integrity and quality controls:** repeat suppression, creator/content diversity, rate/velocity anomalies, and defenses against coordinated or purchased engagement. Reports and rate limits exist, but do not constitute these algorithms.
8. **Evaluation/feedback:** offline relevance metrics and safety checks, followed by controlled exposure and user feedback. No exposure denominator or recommendation dismissal/feedback record exists today.

## G. Recommended Implementation Architecture

- Keep the implementation inside the existing Flask application. Add a small `app/recommendations/` package only when the first recommendation behavior is approved; do not introduce a microservice, external AI service, or new database.
- Define separate, reusable bounded entry points (for example, professional, job, organization, and feed candidate rankers) over shared eligibility helpers. Routes should call these services; do not duplicate ranking SQL in templates/routes.
- Start with deterministic, explainable rules. Produce a bounded list with stable tie-breaking and a short reason code derived only from permitted signals. Keep candidate retrieval and scoring paginated/batched; avoid loading the entire graph or all candidates into Python.
- Treat authorization as a hard precondition, not a score: apply public-profile and field-visibility rules, account/verification/moderation state, post audience, organization visibility, block state, and relevant membership/application permissions before scoring. Recheck access when the destination is opened.
- Use only explicit, purpose-appropriate information. Do not infer sensitive traits. Do not use private messages, application documents/cover letters, internal recruiter notes, or private profile fields as generic recommendation inputs.
- Preserve a chronological feed fallback. Separate relevance from popularity, use age-aware and exposure-aware metrics if later approved, and include freshness/diversity and duplicate suppression as guardrails rather than maximizing raw interaction count.
- For the first people-discovery version, existing profile, network, and visibility tables are sufficient. Do not create new tables merely to store a score that can be computed cheaply. If feed ranking is later pursued, first define retention, consent/notice, event purpose, data minimization, and deletion policy for exposure/feedback telemetry; reuse `ActivityAuditEvent` only if its audit semantics and retention are explicitly suitable, rather than silently turning an audit log into an analytics event stream.
- Add unit tests around eligibility, privacy, deterministic ranking, tie-breaking, and cold-start behavior, plus query-count/performance tests for measured hot paths. Evaluate with representative synthetic or properly de-identified data before real-user rollout.

## H. Implementation Roadmap

1. **Agree on product and data policy:** define goals, candidate explanations, excluded signals, visibility/block rules, retention, user controls, and evaluation measures for each engine.
2. **Build the first bounded feature—professional discovery:** introduce a reusable rule-based service from current public profile/network data. Start with hard eligibility, shared visible skills/interests and industry, optional visible region and mutuals, deterministic ordering, exclusions, and a fallback for sparse profiles. No schema change is needed for this first cut.
3. **Establish recommendation evaluation:** test privacy/exclusion invariants and query behavior; collect explicit, minimal feedback only if approved. Establish relevance and exposure/diversity measures before optimizing click or engagement rates.
4. **Add career matching:** refine candidate preference capture (e.g. location/work arrangement/salary expectation only with user approval), define structured scoring for job skills and experience, and use existing jobs/applications/saved jobs with strict role and purpose controls.
5. **Add networking intelligence:** extend discovery with mutual graph and complementary-skill signals, reusing the professional-discovery eligibility/service rather than a second independent recommender.
6. **Prepare feed intelligence telemetry and policy:** decide whether exposure/feedback data is necessary and acceptable, then implement only the approved minimal telemetry and retention/deletion behavior. Validate against chronological baselines.
7. **Introduce feed ranking and engagement trends gradually:** add a feature-flagged, explainable score, freshness, diversity/repeat controls, and trend windows; compare against the chronological feed with monitoring and a rollback path.
8. **Operationalize:** benchmark PostgreSQL plans, monitor latency and query counts, review fairness/privacy outcomes, and revisit indexes/caching based on measured traffic and data scale.

## I. Risk Assessment

| Risk | Assessment and mitigation |
|---|---|
| Privacy/authorization leakage | **High if candidate filtering is implemented separately from route policy.** Public profile and field-level flags, post audiences, blocks, account state, organization visibility, and application permissions already vary by feature. Reuse authorization/eligibility logic and test blocked/private/removed-account cases. |
| Sensitive/private data repurposing | **High.** Profile contact details, private profile sections, messages, application documents, and internal recruiter notes are not general-purpose signals. Exclude them unless a narrow, user-visible purpose and access policy is explicitly approved. |
| Popularity and exposure bias | **High for feed/trending.** The app stores interactions but not impressions; counts favor older or more-exposed content and established users. Do not rank by raw counts alone. |
| Fairness and cold start | **Moderate/high.** Optional profile data, sparse skills/interests, geographic concentration, and recent-update ordering can systematically disadvantage new or less-complete profiles. Use cold-start fallbacks, test segment outcomes, and avoid using protected/sensitive proxies. |
| Manipulation and spam | **Moderate.** Rate limiting, moderation/report workflows, and uniqueness constraints exist, but there is no coordinated behavior or engagement-velocity detection. A popularity ranker without controls would create incentives to game interactions. |
| Data quality | **Moderate.** Profile and job inputs are incomplete; skills/interests and job qualifications are not a fully curated ontology. Normalize and validate terminology before treating text equality as deep semantic similarity. |
| Query and availability impact | **Moderate.** Existing list views already have query and pagination costs; scoring broadly, per-row lazy loading, union counts, and leading-wildcard search can degrade latency. Benchmark representative queries and keep recommendations bounded. |
| Outcome interpretation | **Moderate.** Saves, follows, applications, and recruiter status are observable behaviors, but they are not equivalent to preference, fit, or successful outcomes. Avoid training or tuning on these without explicit definitions and bias review. |
| Audit-data purpose/retention | **Needs policy review.** Activity audit rows are account-linked selected actions. The code prunes old rate-limit buckets, but no comparable analytics-event retention pipeline was found. Do not add recommendation tracking to an audit table without reviewing semantics, access, retention, and deletion. |

## Audit Limits and Validation

- Inspected application structure, relevant route/service/model implementations, ORM table/index metadata, and migration-defined indexes. The ORM metadata reports 56 declared tables.
- No `*test*.py` files were found in the repository. This audit did not execute authentication, feed, search, or database integration tests because the requested scope was read-only analysis and no relevant test suite was found.
- No production database contents, traffic metrics, database query plans, live browser behavior, or deployed configuration were accessed. Performance observations are code-based risks to measure, not measured production incidents.
- No application code, schema, dependencies, or configuration were modified. This report is the only file created for the audit.

**Recommended first algorithm:** a privacy-first, explainable **professional discovery ranker**. The project already has structured professional signals and network/visibility rules, so it can deliver a bounded initial feature without a schema change or new infrastructure. Establish hard eligibility and exclusion tests before tuning relevance; defer feed ranking until exposure and feedback policy/data are addressed.
