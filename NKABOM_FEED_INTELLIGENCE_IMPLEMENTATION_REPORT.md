# Nkabom Feed Intelligence Implementation Report

## 1. Existing feed architecture

- `app/feed/routes.py` serves the HTML timeline and the existing `/api/v1/feed` timeline and interaction APIs.
- `app/feed/services.py` builds a chronological union of original posts and reposts, applies visibility and moderation rules, paginates results, and batches reaction/comment/repost counts.
- Feed posts store `public` or `connections` audience, moderation state, soft deletion, and optional media. Reactions, comments, and reposts are persistent records with their own timestamps.
- The feed currently uses numbered pagination. No feed infinite-scroll implementation was found.
- Existing feed interactions are protected by authenticated routes, CSRF on cookie-authenticated form requests, and existing interaction rate limits.
- No saved-post model or feed bookmark workflow was found. `SavedJob` is unrelated to feed posts.
- The feed has no durable event representing a server-returned item, a rendered item, or a visibly displayed item. A page request cannot be treated as an impression.

## 2. Telemetry events implemented and deferred

No new event records or telemetry endpoint were added.

Meaningful existing interactions can already be derived from authoritative records:

- `POST_REACTION`: `PostReaction`, excluding reaction rows outside the requested time window.
- `POST_COMMENT`: non-deleted `Comment` records in the time window.
- `POST_REPOST`: `Repost` records in the time window.

The new bounded aggregation service returns counts and a distinct engaged-user count only. It excludes self-engagement, deleted comments, inactive/unverified/suspended actors, and content that the given viewer is not allowed to see.

Deferred because reliable deduplication needs reviewed persistent storage:

- `POST_IMPRESSION` (visible display), as distinct from returned or rendered.
- `POST_CLICK`, `POST_EXPAND`, and `POST_SHARE`.
- Explicit server-returned and client-rendered exposure records.
- `POST_SAVE`; no feed-save feature exists.

The existing `ActivityAuditEvent` table was not repurposed: it is a general audit log without an event-level uniqueness key or exposure semantics, so it cannot reliably deduplicate retries or repeated browser events.

## 3. New and modified files

Created:

- `app/recommendations/feed_scoring.py`: pure, deterministic scoring, recency and dampened engagement signals, missing-signal renormalization, and repeated-author suppression.
- `app/recommendations/feed_services.py`: batched, viewer-visibility-aware aggregation of existing feed interactions with a maximum batch of 50 posts and a default seven-day window.
- `tests/test_feed_intelligence.py`: focused scoring, aggregation, visibility, pagination, authentication, and query-growth tests.
- `NKABOM_FEED_INTELLIGENCE_IMPLEMENTATION_REPORT.md`: this report.

Modified:

- `app/feed/services.py`: eager-loads post author profiles and media when assembling a feed page to avoid per-post profile/media fetches.
- `app/config.py`: adds `FEED_INTELLIGENCE_WEIGHTS`.

The worktree already contained other unrelated changes before this phase; they were preserved.

## 4. Scoring architecture

Ranking is a testable calculation only; it is not connected to feed retrieval or production ordering.

Default configurable weights:

| Signal | Weight |
|---|---:|
| Relationship relevance | 25% |
| Shared professional interests | 20% |
| Industry relevance | 15% |
| Topic relevance | 10% |
| Recency | 20% |
| Engagement | 10% |

Each available signal is normalized to `[0, 1]`; missing signals are omitted and remaining weights are renormalized. Recency uses a 72-hour half-life. Engagement is logarithmically dampened and capped so raw counts cannot dominate. Results are ordered deterministically by score, timestamp, and post ID, with a default maximum of two consecutive posts from one author when an alternative exists. Ineligible candidates are excluded by the scorer.

The scoring interface accepts relationship, professional-interest, industry, and topic signal values from a future authorized signal provider. This phase does not infer topics or retrieve profile signals, and does not use machine learning or external AI.

## 5. Privacy and retention

- Aggregation applies the existing post visibility, moderation, deletion, account-status, and block rules for the supplied viewer.
- Actor IDs are used internally only to compute a distinct-user count; individual engaged-user identities are not returned by the aggregation service or exposed through a new API.
- No impression, click, or viewer-level telemetry is currently persisted. No general engagement analytics are exposed to post authors.
- Existing reaction/comment/repost source records follow their current account/post deletion behavior; this phase does not change it.
- No feed telemetry opt-out setting was found. Because no new exposure telemetry is stored, no new opt-out or retention behavior was introduced.

### Deferred storage proposal (not implemented)

If exposure telemetry is approved, the smallest suitable addition is a dedicated `feed_engagement_events` table for exposure events only, rather than duplicating reaction/comment/repost records:

- Columns: primary key, authenticated `viewer_id`, `post_id`, constrained event type (`item_returned`, `item_rendered`, `post_impression`, `post_click`, `post_expand`, `post_share`), and UTC `created_at`/dedupe-hour.
- Foreign keys to users and posts with cascade deletion so account or post deletion removes associated raw telemetry.
- Unique index on `(viewer_id, post_id, event_type, dedupe_hour)` to collapse repeated renderings, retries, and duplicate browser events within an hour. This intentionally undercounts repeat exposures within that hour rather than inflating them.
- Index on `(post_id, event_type, created_at)` for time-bounded aggregates and `(viewer_id, created_at)` for user-scoped cleanup.
- A scheduled purge after 90 days; retention duration and deployment ownership require product/privacy approval.
- Authenticated, bounded, batched ingestion with CSRF protection for cookie sessions, bearer-token behavior consistent with the app, and rate limiting. The browser should report `post_impression` only after a visibility threshold and dwell duration, not on server return or DOM insertion.

Raw events would identify viewers internally. They must not be exposed to authors; any future analytics should be aggregate-only and access-controlled. Blocks and current post visibility must be checked before accepting exposure events and before using them in viewer-specific ranking. No migration was created; this proposal requires review before any persistent-storage change.

## 6. Database and migration impact

- No tables, columns, indexes, or migrations were created or modified.
- No production database or production user data was accessed.
- Existing migrations remain untouched.
- The new aggregation reads existing records using bounded batches and a time window.

## 7. API and frontend

- No telemetry API was added because there is no approved durable deduplication store.
- Existing feed, reaction, comment, repost, and moderation API routes remain registered. The existing reaction API was checked for unauthenticated access and returns the established 401 authentication response.
- No template or JavaScript changes were made. Existing numbered pagination, chronological ordering, and interaction controls remain unchanged.
- No internal ranking score is added to the public response.
- No browser-level responsive or interaction testing was performed for this phase because the frontend was intentionally unchanged.

## 8. Performance considerations

- Engagement aggregation accepts at most 50 post IDs and performs a fixed set of grouped/batched queries rather than per-post queries.
- Feed post assembly now eager-loads author profiles and media. A SQL query-count test confirmed that loading one versus twelve feed entries does not grow the query count linearly.
- The feed continues to paginate in SQL; this phase does not retrieve all posts or traverse an unbounded relationship graph.
- No cache was added.
- PostgreSQL production query plans were not run.

## 9. Tests and verification

Focused feed-intelligence tests: **11 passed**.

Complete existing test suite: **59 passed**.

`python -m compileall -q app tests`: **passed**.

Feed blueprint/API route registration check: **passed**.

`git diff --check`: **passed**; Git reported pre-existing line-ending warnings in unrelated templates.

Test coverage includes:

- Distinct-user aggregation, time-window filtering, and exclusion of self, inactive actors, deleted posts/comments, moderated posts, and inactive post authors.
- Viewer-specific private-post and block eligibility.
- Input bounds and validation.
- Missing-signal weight renormalization, ineligible-candidate exclusion, deterministic tie-breaking, recency, dampened engagement, and author diversity.
- Chronological results, page boundaries, distinct pagination, and bounded SQL query growth.
- Authentication of the existing reaction API.

Impression deduplication, telemetry event endpoint validation, telemetry-specific CSRF/rate-limit behavior, and click/expand events are not testable yet because those events and endpoints were deliberately deferred. Existing UI interaction actions remain on their prior routes and policies.

## 10. Outstanding deployment or manual verification

- No deployment or production verification was performed.
- Review and approve the proposed telemetry schema, retention, viewer-identification policy, and opt-out expectations before creating any migration.
- If approved, implement and test the event ingestion path, browser visibility/dwell observation, batching, deduplication, rate limits, and retention job before using impressions in ranking.
- Run PostgreSQL performance checks and manual browser/device verification after any future telemetry UI changes.
- Keep any future ranked feed behind a non-production evaluation until signal quality, privacy, and ranking behavior have been reviewed.

## 11. Chronological feed behavior

Chronological ordering remains unchanged in both the HTML timeline and existing feed API. Scoring utilities are not wired into production feed ordering; the existing chronological feed remains the fallback.
