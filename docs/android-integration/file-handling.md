# Android File and Media Handling

## Existing storage and validation

[`app/services/media_service.py`](../../app/services/media_service.py) defines a `MediaStorage` protocol. Unless an adapter is injected into `app.extensions`, it uses `LocalMediaStorage` rooted at `PROFILE_MEDIA_ROOT` or `instance/profile-media`. Keys are validated against traversal and absolute-path forms. Files are written through a temporary file and atomic replace, with restrictive permissions attempted. This is a local filesystem implementation, not evidence of an object-storage deployment.

Configured limits from [`app/config.py`](../../app/config.py):

- Profile and organization images: 5 MiB default, 20 million pixels maximum; JPEG, PNG and WebP input, normalized to JPEG.
- Feed media: 50 MiB default; JPEG/PNG/WebP images normalized to JPEG, MP4 and WebM accepted as videos.
- Recruitment documents: 10 MiB per file default; PDF signature plus `.pdf`, or validated macro-free DOCX. DOCX archive entry count and expansion size are bounded and path traversal/encrypted archives are rejected.
- `MAX_CONTENT_LENGTH` is at least the largest configured file limit plus 1 MiB; multi-file request size remains bounded by this request-wide limit.

The application has data-model relationships for profile media keys, organization logo/cover keys, feed media records, and application-document metadata/storage keys. No private document bytes or storage keys should be returned to the Android UI.

## Existing routes

| Operation | Existing route | Request/response | Authorization and Android notes |
|---|---|---|---|
| Profile/cover image upload | **No `/api/v1` upload route.** Browser flow: `POST /profiles/me/edit`, multipart fields `profile_photo` and `cover_photo`, plus browser CSRF/form handling. | Uses the same image validation/storage service; redirect/flash response, not JSON. | Authenticated owner. Add a versioned multipart JSON/API-compatible handler before Android profile-photo editing. |
| Profile/cover image download | `GET /profile-media/<user_id>/<slot>/<filename>` | JPEG binary; private/no-store and `X-Content-Type-Options: nosniff`. | Public profile images are readable to public viewers; owner can read own private profile image; blocked/private viewers are hidden as 404. Use URL from profile payload and don't construct storage paths. |
| Organization logo/cover upload | `POST /api/v1/organizations/<organization_id>/media/<slot>` | Multipart part `image`; slot `logo` or `cover`; `201 {"status":"updated","slot":...}`. | Organization owner/admin only. Session CSRF applies. Image normalized to JPEG. |
| Organization logo/cover download | `GET /api/v1/organizations/<organization_id>/media/<slot>`; public slug route `GET /organizations/<slug>/media/<slot>` also exists. | JPEG binary. | Public organization is public; private organization image requires active membership. The versioned route returns binary, not a JSON envelope. |
| Feed image/video upload | `POST /api/v1/feed/posts` and `PUT`/`PATCH /api/v1/feed/posts/<post_id>` | JSON or multipart; multipart scalar fields `content`, `audience`, optional file part `media`. | Authenticated active author; updates are author-only. Session CSRF applies. File validation and size checks are in the shared storage service. |
| Feed media download | `GET /feed/media/<post_id>` | Binary with stored image/video MIME; private/no-store, `nosniff`; video response has restrictive CSP. | Re-checks post visibility, connections audience, active/verified authors and blocks for each request. URL appears in the feed's media object. |
| Application documents upload | `POST /api/v1/applications` or `POST /api/v1/jobs/<job_id>/applications` | Multipart scalar `job_id` (only generic application route), optional `cover_letter`; repeated file field `documents` must pair by index with repeated form field `document_types`. | Authenticated active applicant; job must be public/open; required document types are enforced. Up to 10 files, unique document types, per-file size/type validation. CSRF applies. |
| Private application document download | `GET /api/v1/applications/<application_id>/documents/<document_id>` | Binary attachment with stored MIME and sanitized original filename in `Content-Disposition`. | Only applicant or an active owner/admin/recruiter membership for the job organization. Authorization is re-evaluated in the service; never make these files public or expose a raw storage key. |

The profile-edit HTML route is the only profile image write flow found. No generic CV upload endpoint exists; application documents are created with an application. No messaging attachment endpoint was found.

## Android client guidance

- Use HTTPS, the existing application origin, and the HTTP client’s multipart streaming APIs. Avoid loading large media fully into memory.
- Keep field names exact: `image`, `media`, or repeated `documents` plus matching repeated `document_types`. Multipart requests still need the current session CSRF header/cookie until the bearer-auth path is implemented.
- Respect returned image URLs. Public profile/organization images may be loaded directly; private profile and organization routes still evaluate current viewer membership/ownership. Keep authenticated download handling separate from public image loading.
- For private application files, use an authenticated request and save to app-private storage; honor attachment filename and MIME only after the server authorizes access. Do not log filenames or cover-letter/document content unnecessarily.
- Handle `404` as private, absent, or no-longer-accessible rather than retrying another URL. Don't build storage keys from user input.
- Do not embed storage credentials or signed permanent URLs in the app.

## Gaps and recommended changes

| Gap | Existing behavior / Android incompatibility | Recommended change | Relevant sources | Migration | Security implications |
|---|---|---|---|---|---|
| Profile image writes are HTML-only | `/profiles/me/edit` binds browser form fields and redirects; Android needs a JSON/API response. | Add `POST /api/v1/profiles/me/media/<slot>` accepting multipart `image`, returning the resulting media URL/profile; reuse `upload_profile_image`, validation and owner checks. | `app/profiles/routes.py`, `app/profiles/services.py`, `app/services/media_service.py` | No schema change; profile media keys already exist. | Keep owner-only write access, CSRF for cookie auth, strict slot/type/size validation and do not accept client storage keys. |
| Local storage may not be shared | Default files are under the Flask instance's local directory; a deployment with multiple workers/instances may not share files. | Supply persistent shared storage or implement the existing `MediaStorage` protocol with object storage; preserve database keys and authorization wrappers. | `app/services/media_service.py`, `app/config.py` | No DB migration if key semantics remain stable. | Ensure private documents remain private; object ACLs must not become public, and storage credentials stay server-side. |
| Binary endpoints have uneven cache/security headers | Profile/feed responses set private/no-store and `nosniff`; organization and application document send_file routes do not set the same explicit headers. | Apply consistent `Cache-Control`/`nosniff` and appropriate content disposition to private downloads; choose deliberate caching for public images. | `app/profiles/routes.py`, `app/feed/routes.py`, `app/companies/routes.py`, `app/applications/routes.py` | No. | Prevent shared-cache leaks and MIME sniffing; don't accidentally cache private CVs. |
| Multi-file boundary | Each document is bounded and request-wide `MAX_CONTENT_LENGTH` is set, but the total request limit applies across all files. | Document total limits in Android UX and return a JSON 413 error through API handling. | `app/config.py`, `app/services/media_service.py`, `app/applications/routes.py` | No. | Enforce limits server-side even if client pre-validates. |

## Verified/private-data boundaries

- Profile serializer applies visibility flags to phone, location, skills and career sections. Public endpoints do not include email or private document data.
- Organization summary includes contact details on the public organization list and public detail; private organization detail includes contacts only to members. This is actual current behavior and should be confirmed as intentional product policy before adding additional projections.
- Application response includes cover letter and document metadata to the applicant and authorized recruiters; internal notes are included only in recruiter mode. The authorized download service checks application access before opening storage.
- The application has no file upload API for private profile CV storage, and no messaging media attachment model/API was found.
