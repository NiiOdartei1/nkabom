# Nkabom API Inventory for Android

This inventory describes all API endpoints available to the official Nkabom Android application.

## Shared API behavior

- Native API requests use **`Authorization: Bearer <access_token>`** authentication.
- Mobile endpoints are located under `/api/v1/mobile/auth/*` and support opaque, rotating access and refresh tokens.
- Web cookie-authenticated browser endpoints require `CSRFProtect` headers (`X-CSRFToken`). Native Bearer requests without session cookies are exempt from CSRF checks.
- All JSON handlers return `application/json`; errors follow the standard format:
  ```json
  {
    "error": {
      "code": "ERROR_CODE",
      "message": "Human readable description"
    }
  }
  ```

---

## 1. Native Mobile Authentication (`/api/v1/mobile/auth`)

Source: [`app/mobile_auth/routes.py`](../../app/mobile_auth/routes.py), [`app/mobile_auth/services.py`](../../app/mobile_auth/services.py).

| Method and URL | Auth | Request Body | Success Response | Errors & Security |
|---|---|---|---|---|
| `POST /api/v1/mobile/auth/register` | Public | JSON: `full_name`, `email`, `password`, optional `device_name`, `device_platform`, `device_id` | `201` with `user`, `tokens`, `session` (or `verification_required`) | Duplicate email `409`, invalid payload `400`. |
| `POST /api/v1/mobile/auth/login` | Public | JSON: `email`, `password`, optional `device_name`, `device_platform`, `device_id` | `200` with `user`, `tokens` (`access_token`, `refresh_token`), `session` | Invalid credentials `401`, suspended/unverified `403`, rate limited `429`. |
| `POST /api/v1/mobile/auth/refresh` | Public | JSON: `refresh_token` (or Bearer header) | `200` with updated `tokens` & `session` | Expired `401`, reuse detected `401` (revokes session family). |
| `POST /api/v1/mobile/auth/logout` | Bearer | No body | `200 {"status":"logged_out"}` | Revokes current device session. `401` if invalid. |
| `POST /api/v1/mobile/auth/logout-all` | Bearer | No body | `200 {"status":"all_sessions_logged_out"}` | Revokes all active sessions for caller. |
| `GET /api/v1/mobile/auth/me` | Bearer | No body | `200 {"user":{"id","full_name","email","email_verified"}}` | Expired/invalid access token `401`. |
| `GET /api/v1/mobile/auth/sessions` | Bearer | No body | `200 {"sessions":[{"id","device_name","device_platform","last_used_at","is_current"}]}` | Returns list of caller's active device sessions. |
| `DELETE /api/v1/mobile/auth/sessions/<session_id>` | Bearer | Path: `session_id` | `200 {"status":"session_revoked"}` | Session not found or non-owned `404`. |

---

## 2. Legacy Browser Authentication & CSRF (Web Prototype Compatibility)

Source: [`app/auth/routes.py`](../../app/auth/routes.py), [`app/auth/services.py`](../../app/auth/services.py).

| Method and URL | Authentication / request | Success | Errors, pagination, CSRF, Android readiness |
|---|---|---|---|
| `GET /api/v1/auth/csrf` | Public; no body. | `200 {"csrf_token": "<token>"}`. | Initializes Flask-WTF session state. |
| `POST /api/v1/auth/register` | Public JSON object: `full_name`, `email`, `password`. | `201 {"user":...}`. | Web session registration. |
| `POST /api/v1/auth/login` | Public JSON: `email`, `password`. | `200 {"user":...}`; sets Flask-Login session cookie. | Session-cookie dependent, not bearer-token auth. |
| `POST /api/v1/auth/logout` | Authenticated session. | `200 {"status":"signed_out"}`. | Clears current web cookie session. |

---

## 3. Professional profiles, sections and lookup data

Source: [`app/profiles/routes.py`](../../app/profiles/routes.py).

| Method and URL | Authentication / request | Success | Errors, pagination, CSRF, Android readiness |
|---|---|---|---|
| `GET /api/v1/profiles/regions` | Public; no body. | `200 {"regions":[{"code","name"}]}`. | No pagination. Ready as a lookup. |
| `GET /api/v1/profiles/me` | Bearer / Session. | `200 {"profile":{...,"completion":{...}}}`. | Returns current authenticated profile. |
| `PUT`, `PATCH /api/v1/profiles/me` | Bearer / Session; JSON object. | `200 {"profile":...}`. | Updates profile fields. |

---

## 4. Connections, requests, follows and blocks

Source: [`app/network/routes.py`](../../app/network/routes.py).

| Method and URL | Permission / request | Success | Errors and notes |
|---|---|---|---|
| `POST /api/v1/network/requests/<user_id>` | Bearer / Session active requester. | `201 {"request":...}`. | Sends connection request. |
| `GET /api/v1/network/connections` | Bearer / Session. | `200 {"people":[...]}`. | Returns connections. |

---

## 5. Feed, posts, reactions, comments and reports

Source: [`app/feed/routes.py`](../../app/feed/routes.py).

| Method and URL | Authentication / request | Success | Errors, pagination, CSRF, readiness |
|---|---|---|---|
| `GET /api/v1/feed` | Public / Bearer / Session; `page=1`, `per_page=20`. | `200 {"items":[...],"pagination":...}`. | Returns timeline items. |
| `POST /api/v1/feed/posts` | Bearer / Session active user. | `201 {"post":...}`. | Creates new post. |

---

## 6. Jobs and opportunities

Source: [`app/jobs/routes.py`](../../app/jobs/routes.py).

| Method and URL | Authentication / request | Success | Errors, pagination, CSRF, readiness |
|---|---|---|---|
| `GET /api/v1/jobs` | Public / Bearer; query filters `q`, `location`. | `200 {"jobs":[...],"pagination":...}`. | Returns public job listings. |
| `GET /api/v1/jobs/<job_id>` | Public / Bearer. | `200 {"job":...}`. | Returns job details. |
