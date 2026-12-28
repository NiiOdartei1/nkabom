# Android Native Authentication and Mobile Session Design

## Native Mobile Authentication Architecture

Nkabom platform provides a dedicated, high-security **Native Mobile Authentication** system under the `/api/v1/mobile/auth/` namespace.

The mobile authentication system operates alongside the existing Flask web cookie authentication without modifying or weakening web CSRF or session security.

### Core Specifications

- **Access Token TTL**: 15 minutes (900 seconds), configurable via `MOBILE_ACCESS_TOKEN_TTL_SECONDS`.
- **Refresh Token TTL**: 30 days (2,592,000 seconds), configurable via `MOBILE_REFRESH_TOKEN_TTL_SECONDS`.
- **Token Format**: High-entropy cryptographically generated random strings (`nka_<32_bytes_urlsafe>` and `nkr_<32_bytes_urlsafe>`).
- **Database Storage**: Raw tokens are **never stored** in PostgreSQL. Only SHA-256 digests (`access_token_hash` and `refresh_token_hash`) are persisted.
- **Refresh Rotation & Reuse Detection**: Every refresh call atomically revokes the presented refresh token and issues a new pair. If a previously rotated refresh token is presented, the system detects reuse, revokes all active device sessions in that `family_id` chain, and logs a security audit event.
- **Account Security & Invalidation**: Account suspension or password changes increment `user.auth_version`, which immediately invalidates all issued mobile access tokens and refresh tokens.

---

## Endpoint Inventory (`/api/v1/mobile/auth`)

| Endpoint | Method | Auth | Description |
|---|---|---|---|
| `/api/v1/mobile/auth/register` | `POST` | Public | Register a new mobile account. Returns `201` with user and tokens (or verification state). |
| `/api/v1/mobile/auth/login` | `POST` | Public | Sign in with email and password. Returns `200` with user, Bearer access token, and refresh token. |
| `/api/v1/mobile/auth/refresh` | `POST` | Public | Rotate refresh token and obtain new access & refresh tokens. |
| `/api/v1/mobile/auth/logout` | `POST` | Bearer | Revoke current device session. |
| `/api/v1/mobile/auth/logout-all` | `POST` | Bearer | Revoke all active device sessions for the authenticated user. |
| `/api/v1/mobile/auth/me` | `GET` | Bearer | Fetch profile summary of current authenticated user. |
| `/api/v1/mobile/auth/sessions` | `GET` | Bearer | List active device sessions for current user. |
| `/api/v1/mobile/auth/sessions/<session_id>` | `DELETE` | Bearer | Revoke a specific device session by ID. |

---

## Authentication Contract Details

### 1. Login Request (`POST /api/v1/mobile/auth/login`)

**Request**:
```json
{
  "email": "kwame@example.com",
  "password": "SecurePassword123!",
  "device_name": "Google Pixel 8",
  "device_platform": "android",
  "device_id": "optional-device-hardware-id"
}
```

**Response (`200 OK`)**:
```json
{
  "user": {
    "id": 1,
    "full_name": "Kwame Mensah",
    "email": "kwame@example.com",
    "email_verified": true
  },
  "tokens": {
    "token_type": "Bearer",
    "access_token": "nka_...",
    "refresh_token": "nkr_...",
    "access_expires_in": 900,
    "refresh_expires_in": 2592000
  },
  "session": {
    "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "device_name": "Google Pixel 8",
    "device_platform": "android",
    "is_current": true
  }
}
```

### 2. Protected API Authorization Header

Subsequent requests to protected `/api/v1/*` endpoints must pass:
```http
Authorization: Bearer nka_...
```

### 3. Refresh Request (`POST /api/v1/mobile/auth/refresh`)

**Request**:
```json
{
  "refresh_token": "nkr_..."
}
```

**Response (`200 OK`)**:
```json
{
  "user": { ... },
  "tokens": {
    "token_type": "Bearer",
    "access_token": "nka_new...",
    "refresh_token": "nkr_new...",
    "access_expires_in": 900,
    "refresh_expires_in": 2592000
  },
  "session": { ... }
}
```

---

## Machine-Readable Error Codes

| Error Code | HTTP Status | Meaning |
|---|---|---|
| `INVALID_CREDENTIALS` | `401` | Incorrect email or password. |
| `AUTHENTICATION_REQUIRED` | `401` | Missing or invalid `Authorization: Bearer` header. |
| `EXPIRED_ACCESS_TOKEN` | `401` | Access token expired. Issue `POST /refresh`. |
| `INVALID_REFRESH_TOKEN` | `401` | Refresh token was not found or is invalid. |
| `REFRESH_TOKEN_EXPIRED` | `401` | Refresh token expired (>30 days). User must sign in. |
| `REFRESH_TOKEN_REUSE_DETECTED` | `401` | Stolen or previously rotated refresh token reuse attempt. Entire token family revoked. |
| `SESSION_REVOKED` | `401` | Session explicitly revoked by user or administrator. |
| `ACCOUNT_UNAVAILABLE` | `403` | User account suspended or pending email verification. |
| `RATE_LIMITED` | `429` | Too many failed authentication attempts. |

---

## Security Safeguards

1. **No Token Persistence in Plaintext**: Neither access nor refresh tokens are stored in plain text anywhere on the server.
2. **CSRF Isolation**: The `/api/v1/mobile/auth/` blueprint and valid Bearer requests (without session cookies) bypass CSRF. All browser/cookie-authenticated web requests strictly enforce Flask-WTF CSRF protection.
3. **Audit Logging**: Login attempts, session creation, refresh rotation, token reuse detection, and session revocations are recorded in `auth_audit_events`.
