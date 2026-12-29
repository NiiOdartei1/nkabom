# Nkabom Engagement Intelligence Implementation Report

## 1. Existing architecture inspected

Feed content is stored in `feed_posts`, with reactions, comments, reposts, reports, and moderation actions in their existing tables. Posts have an individual user author, an audience setting, a moderation state, and soft deletion. The admin area already provides administrator-only views and APIs; recommendation endpoints are registered through the existing recommendations blueprint.

The existing schema does not record feed impressions, views, clicks, or saves. Post records have no organization owner, so organization-owned content analytics cannot be correctly scoped from existing data.

## 2. Metrics implemented

Professional analytics include:

- Published visible posts for the selected period.
- Reaction, non-deleted comment, and repost event totals.
- Distinct eligible professionals who engaged, excluding the author.
- Daily event counts and breakdowns by audience and post type.
- Recent seven-day event totals compared with the preceding seven days.
- A paginated list of best-performing posts.

Administrator analytics include:

- Published visible posts and reaction, comment, and repost totals.
- Daily platform engagement and breakdowns by post type.
- Distinct content participants, counting eligible post authors and engagers once.
- Post-report submissions, moderation actions, statuses, and daily trends.

Event totals are explicitly distinguished from unique participants. No impressions, reach, click-through rates, or engagement rates are reported.

## 3. Scoring methodology

Best-performing posts are ranked with a deterministic normalized score:

- Reactions: 20%, capped at 50.
- Comments: 30%, capped at 30.
- Reposts: 20%, capped at 20.
- Distinct engaged professionals: 30%, capped at 50.

Posts created within the final seven days of the selected date window receive the full score; older posts receive a bounded 0.9 multiplier. Ties are resolved by post creation time and post ID. Self-engagement is excluded. Score values are internal and are not returned by the API or shown in the UI.

Recent and preceding seven-day event totals provide an aggregate momentum comparison. Per-post velocity is not calculated: without exposure denominators, raw rates could imply performance differences that the available records cannot support.

## 4. Professional dashboard

Added a responsive **My Content Analytics** page with date filtering, event totals, unique-engager counts, daily trends, audience and post-type breakdowns, recent activity, paginated best-performing posts, and empty states. It shows only the signed-in professional's own qualifying posts and aggregate interaction counts.

## 5. Organization dashboard

Not implemented. `Post.author_id` only supports user-owned content, and the schema does not establish organization-owned posts. Treating members' personal posts as organization content would infer ownership and expose activity without a valid basis.

## 6. Administrator dashboard

Added an administrator-only engagement dashboard showing platform-level aggregate content and moderation metrics. It does not expose engagement actors, individual user histories, private messages, application information, or recruiter notes.

## 7. API endpoints

- `GET /api/v1/recommendations/engagement/me` — authenticated professional's aggregate analytics and paginated best posts.
- `GET /api/v1/admin/engagement` — administrator-only platform aggregates.

The corresponding pages are `/analytics/my-content` and `/admin/engagement`. Date ranges use inclusive `YYYY-MM-DD` dates, default to the most recent 30 days, and are limited to 365 days. The professional endpoint validates `page` and `per_page` (maximum 50). Analytics requests use the configured rate limit (`RATE_LIMIT_ENGAGEMENT_ANALYTICS`, default 60 per minute). These are read-only GET endpoints; no new state-changing endpoint was added.

## 8. Privacy and authorization safeguards

- Professional data is restricted to the authenticated user's own posts.
- Admin routes use the existing administrator authentication and authorization guards.
- Deleted, moderated, inactive-author, unverified-author, and suspended-author content is excluded from content analytics.
- Interaction events exclude deleted comments, self-engagement, and inactive, unverified, or suspended actors.
- Professional analytics exclude interactions across either-direction user blocks.
- Post content and participant identities are not returned in analytics payloads.
- Only aggregate totals and breakdowns are serialized; the internal ranking score is not exposed.

No exposure telemetry is stored. The proposed `feed_engagement_events` storage was not required for this phase, and no new viewer-identification, hourly deduplication, 90-day retention, deletion, or opt-out behavior was introduced. Existing interaction rows continue to follow their existing lifecycle and deletion behavior. No general analytics view exposes individual viewer identities.

## 9. Files created and modified

Created:

- `app/recommendations/engagement_scoring.py`
- `app/recommendations/engagement_services.py`
- `app/recommendations/engagement_routes.py`
- `app/templates/recommendations/my_content_analytics.html`
- `app/admin/templates/admin/dashboard/engagement.html`
- `app/static/css/engagement_analytics.css`
- `tests/test_engagement_intelligence.py`
- `NKABOM_ENGAGEMENT_INTELLIGENCE_IMPLEMENTATION_REPORT.md`

Modified:

- `app/recommendations/__init__.py`
- `app/admin/routes.py`
- `app/admin/templates/admin/base.html`
- `app/config.py`
- `app/templates/feed/index.html`

## 10. Tests and verification

- Focused engagement tests: **16 passed**.
- Complete existing test suite: **75 passed**.
- `python -m compileall -q app tests`: passed.
- Flask route registration check: all four page and API routes registered.
- Authentication and authorization: anonymous professional API requests are rejected; professional analytics are owner-scoped; regular users are denied admin analytics; authorized administrators can access the admin API and dashboard.
- Privacy, eligibility, date validation, pagination, aggregation, scoring, and bounded query-growth checks: included in the focused tests and passed.

All verification was local. No production environment was accessed or verified.

## 11. Performance considerations

Aggregation is performed with grouped SQL queries and database-side distinct counts. Post scoring and pagination are also performed in SQL, avoiding loading complete post histories into application memory or issuing per-post interaction queries. Date windows and page sizes are bounded. Platform analytics aggregate eligible interaction rows across visible posts; large production datasets should still be monitored for query plans and response time.

## 12. Database and migration impact

No tables, columns, indexes, or migrations were created or modified. Analytics are derived at request time from existing records.

## 13. Outstanding deployment verification

- Verify both dashboards and the date filters in a deployed environment.
- Confirm production database query plans and latency against realistic data volume.
- Confirm the deployment's configured analytics rate limit is appropriate.
- Confirm operational expectations for admin access to aggregate platform metrics.
- No organization engagement dashboard can be added until organization-owned post data and authorization semantics exist.
