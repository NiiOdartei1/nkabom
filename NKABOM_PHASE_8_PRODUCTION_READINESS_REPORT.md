# Nkabom Phase 8 Production Readiness Report

## Overall disposition: READY WITH CONDITIONS

The local audit and targeted corrections passed the full application test suite. The merge migration was exercised on isolated SQLite databases from both parent revisions. Production PostgreSQL and the deployed database's actual Alembic state were not accessed, so staging verification and pre-deployment state checks remain required.

## Findings by classification

| Classification | Finding |
|---|---|
| READY | The Alembic graph has one head, `d2fe5f4473c1`, with `6cb4b8af1392` and `b5d89f71a2e3` as its two parents. |
| READY | The settings migration's columns, primary key, nullable updater foreign key, JSON type, defaults, and downgrade operation match the model's intended schema. |
| READY | All five registered engines retain separate retrieval/scoring behavior and existing API response contracts. Eligibility, visibility, blocking, moderation, and recruiter authorization tests pass. |
| READY | Engine settings are validated, persisted, reflected in subsequent requests, and limited to SuperAdmins. Engagement Intelligence remains read-only. |
| READY | Feed ranking remains disabled and disconnected from production feed retrieval; the feed remains chronological. |
| READY | Instrumentation is aggregate-only, concurrent-safe in tests, and removes its SQL listener when the last in-flight measurement completes. |
| READY WITH CONDITIONS | Migration behavior was verified with SQLite only. Apply and verify it on a PostgreSQL staging copy before production. |
| READY WITH CONDITIONS | Confirm the deployed `alembic_version` and physical schema agree before upgrading; manually reconcile untracked or manually-created sibling-branch tables rather than stamping or blindly upgrading. |
| READY WITH CONDITIONS | Do not use `flask db downgrade -1` at this merge revision; Alembic reports an ambiguous walk. An explicit prior parent revision was verified to remove only the settings table while preserving both parent revisions, but rehearse rollback on PostgreSQL staging. |

No finding was classified NOT READY. Production deployment is conditional on the checks above.

## 1. Migration graph and schema

`flask --app app:create_app db heads` reports exactly one head:

- `d2fe5f4473c1`
- Parents: `6cb4b8af1392` and `b5d89f71a2e3`

The merge revision creates only `recommendation_engine_settings`. Local isolated SQLite checks verified:

- `engine_key`: `VARCHAR(48)`, non-null primary key.
- `enabled`: non-null boolean, database default true; the model also supplies a true default.
- `weights`: nullable JSON.
- `updated_by_id`: nullable foreign key to `administrators.id`, with `ON DELETE SET NULL`.
- `updated_at`: non-null timestamp with server default current time. The model additionally uses SQLAlchemy's `onupdate=func.now()` behavior.
- No secondary index is declared; the primary key supports engine-key lookups. The registry loads all settings in one query.

SQLite reports the timestamp as `DATETIME` and does not preserve PostgreSQL timezone semantics in schema inspection. The migration and model both declare `DateTime(timezone=True)`, but actual PostgreSQL storage behavior was not verified against a PostgreSQL server.

The migration was applied in isolated in-memory databases starting at each parent revision. Alembic applied the missing sibling branch as needed, then applied the merge revision successfully. The migration's own `downgrade()` removed only `recommendation_engine_settings`; existing application tables remained. Explicit downgrade to either parent restored both parent revisions in `alembic_version`, and re-upgrade succeeded. A relative `downgrade -1` at the merge point is ambiguous and should not be used.

**Manual reconciliation cases:** inspect the deployed `alembic_version` and actual schema first. If a sibling migration's tables were created manually or the database was stamped to a revision that does not match its schema, stop and reconcile that mismatch with the database owner. Do not stamp, delete migration files, or rewrite migration history as part of this phase.

## 2. Engine integration, API compatibility, and privacy

The audit covered Professional Discovery, Career Matching, Networking Intelligence, Feed Intelligence, and Engagement Intelligence.

- Registry defaults and persisted overrides are verified. Invalid persisted weight data fails explicitly; incomplete persisted weights inherit defaults. If the settings database is unavailable, recommendation enablement fails closed rather than silently reverting to an enabled default.
- Weight updates reject missing/extra signals, negative values, non-finite values, and zero totals, then normalize accepted values to 100%. Display rounding now preserves an exact 100% total. Disabling an engine preserves its saved weights.
- Existing recommendation endpoints and their pagination/serialization tests pass. Disabled recommendation engines stop before candidate retrieval; Engagement Intelligence cannot be disabled or configured as a recommendation scorer.
- Disabling Discovery or Career Matching no longer breaks the feed, jobs, profile, or employer pages that include optional recommendation widgets. Those pages omit the widget results while disabled; direct recommendation APIs return the existing engine-disabled error.
- Shared eligibility predicates are used only where public, verified, active professional candidates are appropriate. Engine-specific retrieval and authorization remain separate.
- Existing tests cover self-exclusion, inactive/unverified/suspended/private profiles, blocks in both directions, hidden profile fields, private organization memberships, job visibility, recruiter authorization, moderation, and deleted content. Recommendation output does not include private application documents or recruiter notes.
- Admin dashboard access remains available to administrators; settings writes require SuperAdmin. CSRF, unknown engine, read-only engagement settings, invalid weights, and sanitized database-error responses are tested.

## 3. Feed ranking safety

Feed Intelligence remains disabled by default and is marked as not connected to the production path. The chronological feed route does not call `rank_feed_candidates`; existing feed pagination, eligibility, and engagement aggregation tests pass. No ranked results, experiment assignment, or exposure data are sent to users. No experimental ranking was enabled.

## 4. Performance and observability

Instrumentation retains only aggregate request/result/error counts, elapsed-time summaries, SQL statement counts, bounded candidate-pool summaries, and pagination maxima. It does not retain recommendation payloads, user IDs, SQL text, or exception messages. Metrics are process-local, worker-specific, and reset at process restart; they are not durable cross-worker monitoring.

The SQLAlchemy listener now uses a locked, weak-keyed active-measurement count. One listener is shared while measurements overlap and removed after the last in-flight measurement. Tests verify listener cleanup after success, empty results, and errors; a concurrent test verifies request and query counts are not duplicated or corrupted.

The registry settings read is one grouped query. Recommendation candidate queries remain bounded by existing engine limits and pagination. No cache, Redis, telemetry table, third-party monitoring, or new persistent event storage was added.

## 5. Issues found and fixes

1. **Permanent SQL event listener:** it remained attached for the engine lifetime. Changed it to reference-counted, request-scoped registration and cleanup, safe for overlapping requests.
2. **Disabled engine page failures:** inline suggestion widgets propagated `EngineDisabledError` and could break primary feed/jobs/profile/employer pages. These optional widgets now render without recommendation results when their engine is disabled.
3. **Admin form weight values:** HTML form values arrived as strings and failed numeric validation. Values are parsed before validation; invalid/non-finite values remain rejected.
4. **Displayed weights could total 99.98% after rounding:** the rounding residual is now applied deterministically to the largest signal so displayed totals remain 100%.
5. **Admin intelligence database errors:** dashboard and settings paths now roll back, log only the exception class, and return a generic temporary-unavailability response without SQL or exception details.

## 6. Files changed in Phase 8

- `app/recommendations/observability.py`
- `app/recommendations/engine_registry.py`
- `app/admin/routes.py`
- `app/feed/routes.py`
- `app/profiles/routes.py`
- `app/jobs/routes.py`
- `app/applications/routes.py`
- `tests/test_unified_intelligence.py`
- `NKABOM_PHASE_8_PRODUCTION_READINESS_REPORT.md`

No migration file, database schema, production data, or feed-ordering code was changed.

## 7. Tests and verification

- Complete application suite: **97 tests passed**.
- Unified intelligence, recommendation, career, networking, and feed-focused suites: **81 tests passed**.
- Migration graph: one head; merge ancestry confirmed.
- Isolated SQLite migration checks: upgrade from each parent, schema inspection, downgrade table-delta check, and explicit parent rollback/re-upgrade passed.
- Route registration: admin intelligence page/API, settings form/API, and recommendation APIs registered.
- Python compilation: `python -m compileall -q app tests migrations` passed.
- `git diff --check` passed. Git emitted only existing LF-to-CRLF notices for unrelated templates.

## 8. Deployment prerequisites and remaining checks

1. Back up the target PostgreSQL database and inspect its current Alembic revision(s) and physical tables before deployment.
2. Rehearse upgrade, explicit downgrade to a prior parent, and re-upgrade on a PostgreSQL staging copy. Do not use relative `downgrade -1` from this merge revision.
3. If the deployed revision/schema does not correspond, or sibling-branch tables exist without matching Alembic revision state, stop for manual reconciliation; do not auto-stamp.
4. Apply the migration only through the approved deployment process, then verify the table, FK, JSON column, and application access in staging before production.
5. Keep Feed Intelligence disabled and chronological ordering unchanged.
6. Confirm SuperAdmin permissions, CSRF, database-error responses, and per-worker metrics in the deployed configuration.

No production database was accessed, modified, seeded, or migrated during this audit.
