# Android Integration Plan

This is a backend-integration plan only. It does not create an Android project, alter the Flask schema, or add placeholder endpoints.

## Phase 1 — Close contract decisions before Android production work

1. Treat [`api-inventory.md`](api-inventory.md) as the current contract snapshot; create a versioned OpenAPI description from implemented handlers only. `docs/API.md` is empty and no OpenAPI/Swagger contract was found.
2. Product/security decision: prototype with cookie+CSRF, or gate production login on the additive revocable mobile-session design. Recommendation: cookie+CSRF only for a controlled prototype; implement device-bound rotating refresh sessions before production release.
3. Confirm public organization contact-field policy and whether `/api/v1/organizations` should continue exposing contact email/phone.
4. Agree a canonical JSON error envelope and pagination metadata for new mobile endpoints. Standardize only when changing a contract; avoid breaking current web/API clients.
5. Decide the API host, HTTPS ingress, media storage durability and maximum upload sizes for production.

## Phase 2 — Add native authentication without changing web login

1. Add mobile session/token service using existing account verification, active/suspended checks, password hashing, login throttle and audit services.
2. Add short-lived access, rotating refresh, reuse detection, per-device revocation, and password-reset/suspension invalidation.
3. Add a narrow bearer-auth bridge to Flask's existing user principal and CSRF policy. Keep CSRF mandatory for session-cookie requests; bypass it only after successful bearer validation on a no-cookie bearer request.
4. Add account/device/session rate limits, audit events, generic responses and no-credential logging.
5. Add Alembic migration for mobile session/refresh token hashes and lifecycle metadata; add tests for rotation races, replay, logout, password reset and suspension.
6. Validate that all current browser login/logout/remember behavior and CSRF checks still pass before shipping mobile auth.

## Phase 3 — Fill mobile-specific API gaps

1. Add profile/cover image multipart API route reusing the existing service and validation.
2. Normalize API errors for JSON paths, including CSRF failures, 404/405/413/429 and unexpected errors without exposing exception detail.
3. Confirm whether API responses should include `per_page`, `has_next`, `has_prev` consistently; make compatibility-preserving changes.
4. Add application document visibility/authorization tests and explicit no-store/nosniff headers to private file responses.
5. Provide persistent shared media storage for the selected deployment topology.
6. Add push notification registration only if push is an agreed feature; there is no current Firebase/device-token endpoint. Keep push tokens server-side and revocable.

## Phase 4 — Start Android client integration

1. Create a typed API client from the finalized contract; configure HTTPS, timeouts, JSON decoding, multipart streaming, pagination and safe error mapping.
2. Keep auth state in one session manager. For cookie prototype use a cookie jar and CSRF bootstrap; for production mobile tokens use Android Keystore-backed encrypted storage, serialized refresh and logout cleanup.
3. Implement vertical slices in dependency order: registration/sign-in/recovery; profile/read/edit and image upload; people/search/network; feed/interactions; organizations/jobs; applications/private document transfer; messages/read cursors; notifications/preferences.
4. Use only real backend data; no production test accounts, fake API responses, embedded secrets or client-trusted roles.
5. Test against an isolated staging PostgreSQL environment with temporary accounts and cleanup. Never use production account data for development fixtures.

## Phase 5 — Release gates

- Backend auth/session contract and migration reviewed; refresh replay and revoked-account tests pass.
- HTTPS is enforced at ingress; production secure-cookie settings and secret configuration validated.
- API contract tests cover actual response/error shapes, pagination, ownership, account state, CSRF/session compatibility and binary media/document access.
- Android storage review confirms no plaintext passwords or persistent tokens in ordinary preferences/logs.
- Private file download tests prove an unrelated account cannot retrieve an application document.
- Existing Flask web workflows still pass regression checks. Automated test sources were removed earlier at the user's request; restore a project-approved test suite only as a separate, explicit decision.

## Gap-to-work mapping

| Gap | Planned work | Source | Migration |
|---|---|---|---|
| No native revocable token/session support | Phase 2 additive mobile session subsystem | `app/auth/`, `app/__init__.py`, `app/models/identity/` | Yes |
| Profile image upload only via browser form | Phase 3 API multipart route | `app/profiles/routes.py`, `app/profiles/services.py`, `app/services/media_service.py` | No |
| API errors and pagination differ | Phase 1 contract definition, Phase 3 selective normalization | Route modules and `app/__init__.py` | No |
| No push/device registration | Phase 4/feature decision; add only if product requires it | `app/notifications/`, `app/models/communication/` | Likely yes for device-token records |
| Local storage deployment portability | Phase 1 deployment decision, Phase 3 storage adapter | `app/services/media_service.py`, `app/config.py` | No if key semantics stay stable |
| Private binary responses use uneven cache headers | Phase 3 headers and access tests | `app/applications/routes.py`, `app/companies/routes.py`, `app/profiles/routes.py`, `app/feed/routes.py` | No |
