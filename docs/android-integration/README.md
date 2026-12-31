# Nkabom Android Integration Audit

Phase 1 is a read-only audit of the existing Flask application. It documents the current backend as implemented; it does not add Android screens, mobile routes, or a second backend.

## Executive assessment

The repository is a Flask modular monolith backed by SQLAlchemy and Alembic. Its route map contains **103 registered rules under `/api/v1/` across 79 distinct paths**, including the separately protected admin API. The Android-relevant business areas already have real JSON handlers and service-backed persistence for authentication, profiles, search, networking, feed, organizations, jobs, applications, messaging, and notifications.

**Recommendation: Android Studio project work can begin as a client contract/prototype, but production authentication should be an explicit gate.** A native client can call current APIs using the existing Flask session cookie plus CSRF-token flow. There is no bearer-token, refresh-token, or per-device session implementation. Do not treat the current `remember` cookie as a native refresh-token design. Keep all existing web sessions and CSRF protections intact.

| Area | Current status | Main Android consideration |
|---|---|---|
| JSON business APIs | Implemented and registered | Most handlers call existing services and enforce account/ownership rules. |
| Authentication | Session-based | Cookie jar plus CSRF is possible; native token/session lifecycle is not implemented. |
| Uploads | Some multipart API support | Profile photo/cover upload is web-form only; application documents and company/feed media have API handlers. |
| Private documents | Authorized download route exists | Download authorization is per applicant or eligible organization recruiter; never expose storage keys. |
| Error contract | Partly consistent | Domain errors commonly use `{ "error": { "code", "message" } }`; CSRF/default Flask failures can be HTML. |
| Push/realtime | Not found in inspected routes/services | Messaging and notifications are request/polling based; no mobile push-registration API was found. |
| Admin API | Exists, privileged | Superadmin-only settings/delivery APIs are not mobile-user features. |

## Architecture/source map

- Factory, configuration and registered blueprints: [`app/__init__.py`](../../app/__init__.py), [`app/config.py`](../../app/config.py), [`app/extensions.py`](../../app/extensions.py).
- Authentication: [`app/auth/routes.py`](../../app/auth/routes.py), [`app/auth/services.py`](../../app/auth/services.py), [`app/models/identity/__init__.py`](../../app/models/identity/__init__.py), [`app/models/email_verification.py`](../../app/models/email_verification.py).
- Professional profiles and image storage: [`app/profiles/routes.py`](../../app/profiles/routes.py), [`app/profiles/services.py`](../../app/profiles/services.py), [`app/models/professional/__init__.py`](../../app/models/professional/__init__.py), [`app/services/media_service.py`](../../app/services/media_service.py).
- Search, networking and feed: [`app/search/`](../../app/search), [`app/network/`](../../app/network), [`app/feed/`](../../app/feed), and the corresponding `app/models/networking`, `app/models/feed`.
- Organizations, recruitment and applications: [`app/companies/`](../../app/companies), [`app/jobs/`](../../app/jobs), [`app/applications/`](../../app/applications), [`app/models/organizations/__init__.py`](../../app/models/organizations/__init__.py), [`app/models/recruitment/__init__.py`](../../app/models/recruitment/__init__.py).
- Messages and notifications: [`app/messaging/`](../../app/messaging), [`app/notifications/`](../../app/notifications), [`app/models/communication/__init__.py`](../../app/models/communication/__init__.py), [`app/services/notification_service.py`](../../app/services/notification_service.py).
- Admin boundary: [`app/admin/routes.py`](../../app/admin/routes.py), [`app/feed/services.py`](../../app/feed/services.py), and the session-isolation hook in [`app/__init__.py`](../../app/__init__.py).

The factory registers the `public`, `auth`, `profiles`, `feed`, `network`, `companies`, `jobs`, `applications`, `messaging`, `notifications`, `search`, and `admin` Blueprints. `/health` is registered directly by the factory. The route map, rather than older planning documents, is the source of truth for the inventory in [`api-inventory.md`](api-inventory.md).

## Gaps and implementation decision

1. **Native authentication lifecycle:** no access/refresh token endpoints, token verifier, per-device session list/revoke, or refresh-token reuse detection exists. An additive mobile session facility is recommended before production native sign-in; details and migration consequences are in [`authentication-design.md`](authentication-design.md).
2. **Profile media API:** profile/cover image changes are submitted through the HTML edit form. Public/owner-authorized image reads exist, but there is no versioned profile-image upload API.
3. **Contract normalization:** response envelopes, pagination metadata, validation errors, and fallback error responses vary by module. Do not rewrite these in the audit phase; define a versioned contract and standardize selectively when Android needs the missing behavior.
4. **Realtime delivery:** messaging and notification APIs are polling-oriented; no push token/device registration endpoint was found. Push can be a later additive service.
5. **Storage deployment:** storage has a `MediaStorage` protocol, but the repository default is local filesystem storage. A multi-instance deployment needs a persistent shared volume or a production object-storage adapter.

Gap details, source references, migration needs, and security implications are included in each topical document. Existing web authentication, business services, routes, models, and migrations were not changed.

## Verification performed

- At the time of this audit, `create_app` was initialized using an isolated
  in-memory database. PostgreSQL-only configuration has since replaced that
  test setup; this historical check is not evidence of PostgreSQL operation.
- Enumerated the actual Flask URL map: 103 `/api/v1/` route rules and 79 distinct paths, including admin routes.
- Alembic discovery returned head `6cb4b8af1392`; nine migration version files are present.
- Searched for token/JWT/refresh-token/CORS code and route-level CSRF exemptions; none were found in `app`.
- No automated test directory remains after the earlier requested test cleanup. No tests were recreated or run.

This audit does not claim that a real PostgreSQL service, email provider, production object store, or a deployed HTTPS ingress was exercised.
