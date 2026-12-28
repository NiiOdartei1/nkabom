# Nkabom Phase 3 Implementation Plan

## Summary

This plan implements the PRD's Phase 3 scope: professional search and discovery, connection and follow relationships, content publishing, feed display, comments, reactions, reposts, and reporting. It is scoped to the existing modular Flask monolith and assumes Phase 1 authentication/account foundations and Phase 2 professional profile foundations are available before story implementation begins.

## Technical Context

- Language: Python
- Backend: Flask, Blueprints, Flask-Login, Flask-WTF
- Data: PostgreSQL, SQLAlchemy, Flask-Migrate/Alembic
- Rendering: Jinja2, Bootstrap 5, progressive vanilla JavaScript
- Security: Argon2id, CSRF, resource-level authorization, rate limiting
- Architecture: modular monolith with shared services and resource-level authorization
- Existing skeleton modules: `app/network/`, `app/feed/`, `app/search/`, `app/notifications/`, and `app/models/`

## Constitution Check

No active `constitution.md` was found. The implementation will therefore enforce the PRD's product principles directly:

- Skills and practical experience remain first-class in discovery.
- Public and private profile fields must remain controlled by explicit visibility rules.
- Connections and follows are distinct relationship types.
- Sensitive operations require authentication and resource-level authorization.
- HTML routes and `/api/v1` routes reuse shared services.
- Ghana regions and localities remain extensible and are not limited to Accra.

## Applied Guidelines

- **Guideline:** none applicable
- **Reason:** No migration guideline matches the Flask greenfield implementation in this repository.
- **Repository rules applied:** modular Flask monolith, Blueprint boundaries, SQLAlchemy transactions, Jinja2 rendering, progressive enhancement, and security-by-default.

## Resolved Decisions

- Public professional profiles will be viewable without registration.
- For launch, feed audience choices will be `public` or `connections`; `followers` and selected audiences are deferred.
- Users may publish text, photographs, and videos, but media handling will use existing storage abstractions and validate file type and size.
- Reposts will be stored as feed actions that reference the original post rather than copying it.

## Implementation Steps

### Step 1: [Cross-cutting] Phase 3 foundational data model

Maps to REQ-031, REQ-032, REQ-033, REQ-034, REQ-035, REQ-036, REQ-037.

- Add networking models for connection requests and follows.
- Add feed models for posts, media references, reactions, comments, reposts, and reports.
- Add database constraints for duplicate relationships and unique reactions.
- Add indexes for feed timelines, user search, connection lookups, and comment pagination.

### Step 2: [G1] User discovery and search

Maps to REQ-031.

- Implement paginated people search across name, headline, location, region, district, and skills.
- Add filters for region and district and extensible skill filters.
- Reuse profile visibility rules and exclude blocked users.

### Step 3: [G1] Connection relationships

Maps to REQ-032 and REQ-033.

- Implement send, accept, reject, withdraw, and remove operations.
- Enforce duplicate and self-request constraints.
- Update notification records for relevant connection state changes.

### Step 4: [G1] Follow relationships

Maps to REQ-034.

- Implement follow and unfollow operations independently of connections.
- Preserve separate followers and following lists.
- Prevent following blocked users and expose the relationship to profile routes.

### Step 5: [G2] Feed publishing

Maps to REQ-035 and REQ-039.

- Add create, edit, and delete operations with ownership checks.
- Support text, photographs, videos, audience selection, and basic validation.
- Record reports and allow authors to manage their own posts.

### Step 6: [G2] Feed timeline and discovery

Maps to REQ-036.

- Build a paginated timeline combining public posts and eligible connection posts.
- Exclude blocked and reported-hidden content.
- Keep feed ranking deterministic and query-efficient for initial release.

### Step 7: [G2] Feed interactions

Maps to REQ-037 and REQ-038.

- Implement reactions, comments, nested replies, reposts, and report actions.
- Enforce one reaction per user/post/type.
- Paginate comments and replies and preserve ownership constraints.

### Step 8: [G3] HTML and API surfaces

Maps to REQ-031 through REQ-039.

- Add Jinja2 templates for people search, connection lists, feeds, comments, and post forms.
- Add `/api/v1` endpoints for future clients that reuse the same services.
- Add Bootstrap 5 mobile-responsive markup and accessible form states.

### Step 9: [Cross-cutting] Security, privacy, and verification

Maps to REQ-040 and REQ-041.

- Apply CSRF, login, ownership, blocking, and report authorization rules.
- Add rate limiting to write actions and search.
- Verify private profile fields, application storage boundaries, and auditability.

## Project Structure

```text
app/
  models/networking/
  models/professional/
  network/
  search/
  feed/
  notifications/
  services/
migrations/
```

## Tasks

### Phase 1: Setup

- [ ] T001 [G1] [Plan:1.1] Verify and complete Flask application factory, extension initialization, and Blueprint registration in `app/__init__.py` and `app/extensions.py`.
- [ ] T002 [G1] [P] [Plan:1.1] Define Phase 3 migration configuration and naming conventions in `migrations/`.
- [ ] T003 [G1] [P] [Plan:1.1] Add shared pagination, validation, and authorization helpers under `app/utils/` and `app/security/`.

### Phase 2: Foundational

- [ ] T004 [G1] [Plan:1.1] Implement connection request and follow models in `app/models/networking/__init__.py`.
- [ ] T005 [G2] [Plan:1.1] Implement post, post media, reaction, comment, repost, and report models in `app/models/professional/__init__.py` or a dedicated feed model package.
- [ ] T006 [G1] [P] [Plan:1.1] Create migration constraints and indexes for networking and feed records in `migrations/`.

### Phase 3: User Story - Search People

- [ ] T007 [G1] [US1] [Plan:2.1] Implement paginated people search and filters in `app/search/services.py`.
- [ ] T008 [G1] [US1] [Plan:2.1] Add HTML search routes and template in `app/search/routes.py` and `app/templates/public/index.html`.
- [ ] T009 [G1] [US1] [Plan:2.1] Add JSON `/api/v1/search/people` route backed by the shared search service.

### Phase 4: User Story - Connections

- [ ] T010 [G1] [US2] [Plan:3.1] Implement connection request state transitions in `app/network/services.py`.
- [ ] T011 [G1] [US2] [Plan:3.1] Add connection HTML routes in `app/network/routes.py` and update `app/templates/network/connections.html`.
- [ ] T012 [G1] [US2] [Plan:3.1] Add JSON connection endpoints under `/api/v1/network/`.
- [ ] T013 [G1] [US2] [Plan:3.1] Emit connection notifications through `app/services/notification_service.py`.

### Phase 5: User Story - Follows

- [ ] T014 [G1] [US3] [Plan:4.1] Implement follow/unfollow and follower queries in `app/network/services.py`.
- [ ] T015 [G1] [US3] [Plan:4.1] Add follow controls and separate follower/following views in `app/network/routes.py` and profile templates.
- [ ] T016 [G1] [US3] [Plan:4.1] Add JSON follow endpoints under `/api/v1/network/`.

### Phase 6: User Story - Publishing and Feed

- [ ] T017 [G2] [US4] [Plan:5.1] Implement post create/edit/delete and visibility validation in `app/feed/services.py`.
- [ ] T018 [G2] [US4] [Plan:5.1] Implement secure photo/video media handling in `app/services/media_service.py`.
- [ ] T019 [G2] [US4] [Plan:5.1] Add post forms and routes in `app/feed/forms.py`, `app/feed/routes.py`, and `app/templates/feed/index.html`.
- [ ] T020 [G2] [US4] [Plan:6.1] Implement paginated feed queries in `app/feed/services.py`.
- [ ] T021 [G2] [US4] [Plan:6.1] Add feed JSON endpoints under `/api/v1/feed/`.

### Phase 7: User Story - Interactions

- [ ] T022 [G2] [US5] [Plan:7.1] Implement reactions, comments, nested replies, reposts, and reports in `app/feed/services.py`.
- [ ] T023 [G2] [US5] [Plan:7.1] Add interaction routes and templates in `app/feed/routes.py` and `app/templates/feed/index.html`.
- [ ] T024 [G2] [US5] [Plan:7.1] Add JSON interaction endpoints under `/api/v1/feed/`.
- [ ] T025 [G2] [US5] [Plan:7.1] Emit post and comment notifications through `app/services/notification_service.py`.

### Phase 8: Cross-cutting Quality and Polish

- [ ] T028 [P] [Cross-cutting] [Plan:8.1] Verify keyboard navigation, labels, contrast, mobile layouts, and error states across Phase 3 templates.
- [ ] T029 [P] [Cross-cutting] [Plan:9.1] Add rate limiting and audit logging for high-risk write and moderation actions.

## Requirement Mapping

| REQ ID | Description | Plan Items | Implementation Evidence |
|--------|-------------|------------|------------------------|
| REQ-031 | Search users by name, skills, location, and professional attributes | 2.1 | `app/search/services.py`, `app/search/routes.py`, `app/templates/public/index.html` |
| REQ-032 | Send, accept, reject, and withdraw connection requests | 3.1 | `app/network/services.py`, `app/network/routes.py`, `app/templates/network/connections.html` |
| REQ-033 | Remove connections and view connection lists | 3.1 | `app/network/services.py`, connection API routes |
| REQ-034 | Follow and unfollow accounts independently of connections | 4.1 | `app/network/services.py`, profile and network templates |
| REQ-035 | Create, edit, delete, and report feed posts | 5.1 | `app/feed/services.py`, `app/feed/routes.py`, `app/feed/forms.py` |
| REQ-036 | Display a paginated, relevant feed | 6.1 | `app/feed/services.py`, `app/templates/feed/index.html` |
| REQ-037 | React to posts, comment, reply, and repost | 7.1 | `app/feed/services.py`, feed interaction routes and templates |
| REQ-038 | Control feed audience and prevent blocked-user visibility | 5.1, 6.1, 7.1 | feed visibility fields, block-aware queries, feed routes |
| REQ-039 | Validate text/media posts and secure uploads | 5.1, 9.1 | `app/services/media_service.py`, feed forms, and `app/security/` |
| REQ-040 | Separate HTML and JSON behavior without duplicating business rules | 8.1 | Blueprint services shared by Jinja and `/api/v1` routes |
| REQ-041 | Apply authorization, CSRF, rate limits, and audit logging | 9.1 | `app/security/`, `app/services/` |

