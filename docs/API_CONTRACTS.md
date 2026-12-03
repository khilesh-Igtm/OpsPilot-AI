# API contracts

## Phase 1.2

FastAPI `GET /health` returns HTTP 200 and `{"status":"ok"}` when the API process is responding. It makes no database or provider checks. The browser calls Next.js `GET /api/health` on the web origin. The route verifies the upstream liveness response and returns HTTP 503 with `{"status":"unavailable"}` on a timeout, connection failure, unsuccessful status, or invalid response. The proxy response is non-cacheable.

## Phase 1.3.1

FastAPI `GET /ready` performs a bounded PostgreSQL `SELECT 1`. It returns HTTP 200 with `{"status":"ok"}` on success, HTTP 503 with `{"status":"timeout"}` when the probe deadline expires, and HTTP 503 with `{"status":"unavailable"}` when PostgreSQL is unconfigured or unreachable. A successful probe establishes connectivity only. Use Alembic to check the current schema revision and drift.

Next.js `GET /api/ready` validates the upstream response and also reports proxy deadline expiry as a timeout. Both direct probes and both same-origin proxies send `Cache-Control: no-store`. The users repository has no public routes.

## Phase 1.3.2

The browser and FastAPI use these same-origin auth paths. Every auth response uses no-store. The callback redirects to the configured frontend with a fixed destination and a coarse error on failure.

| Method | Route | Result |
|---|---|---|
| GET | `/api/auth/google/login` | 303 to Google and a ten-minute browser binding cookie |
| GET | `/api/auth/google/callback` | 303 to `/account` or `/?auth=denied\|invalid\|unavailable` |
| GET | `/api/auth/me` | 200 with `user: {id, email, display_name}` and `csrf_token`, 401 if the session is invalid |
| POST | `/api/auth/logout` | 204 with cookie removal, 403 for rejected Origin or CSRF proof |

When the session is valid, logout requires the configured frontend Origin and `X-CSRF-Token` from `/me`. Logout from the configured Origin is idempotent after session revocation. Database failure can return 503. These implemented routes supersede the provisional login and identity paths below.

## Phase 1.3.3

All endpoints below require an active session. Session reads are passive. Mutations also require the exact configured Origin and the session-bound `X-CSRF-Token` returned by `/me`.

| Method | Route | Result |
|---|---|---|
| GET | `/api/auth/sessions` | 200 array of owned active sessions with `id`, `created_at`, `last_activity_at`, `expires_at`, and `current`. |
| DELETE | `/api/auth/sessions/{session_id}` | 204 for an owned session, including an already-revoked row if the caller still has a valid session. Clears the current cookie when revoking the caller. |
| POST | `/api/auth/logout-all` | 204 revoking all of the caller's sessions and clearing the cookie. A revoked caller receives 401 on retry. |
| POST | `/api/auth/activity` | 204 for authenticated interaction. Writes are throttled and absolute expiry stays fixed. |

Expired, invalid, and revoked sessions receive 401. Invalid Origin or CSRF proof receives 403. Missing, malformed, and foreign session IDs have the same 404 response. Service failure can return 503. The established `/me` JSON and idempotent `/logout` contracts are preserved. Responses use no-store and session lists omit token hashes and credentials.

## Phase 1.3.4

| Access | Routes |
|---|---|
| Public | `GET /health`, `GET /ready`, Google login and callback, FastAPI documentation and OpenAPI routes |
| Origin-checked, idempotent | `POST /api/auth/logout`. An active session also requires its CSRF proof. |
| Authenticated | `GET /api/auth/me` |
| Owner-scoped | `GET /api/auth/sessions` |
| Owner-scoped and mutation-checked | `DELETE /api/auth/sessions/{session_id}`, `POST /api/auth/logout-all`, `POST /api/auth/activity` |

FastAPI enforces these policies on direct requests and through the Next.js proxy. The proxy forwards only cookies, Origin and CSRF proof as request headers. A missing, invalid, expired or revoked session or an inactive or deleted account receives `401`. An authenticated mutation with a rejected Origin or CSRF proof receives `403`. Foreign, unknown or malformed session UUIDs receive `404`. The API and proxy both accept hyphenated UUIDs with either hex case. Malformed paths rejected by the proxy receive its generic `404`. Authentication storage errors produce a sanitized `503` and auth responses are non-cacheable.

## Phase 1.3.5 web behavior

The FastAPI contract is unchanged. The same-origin proxy forwards `X-Session-Activity-Interval` from `GET /api/auth/me`. Auth proxy responses use `Cache-Control: private, no-store`. A proxy transport failure or unexpected upstream status returns a sanitized 503 with `code` set to `network` or `malformed` respectively. FastAPI's own 503 remains available as temporary unavailability. The browser checks the shape of a 200 identity response before use.

The web callback maps a successful FastAPI callback to the local account page with a transient sign-in notification marker and maps recognized errors to the local sign-in page. The fixed Google initiation redirect still comes from FastAPI. `/sign-in?next=/account` preserves the existing protected route. Other values fall back to `/account`, including duplicate parameters, encoded aliases, external URLs and auth paths. Neither the return input nor the marker is sent to Google or used as proof of identity.

## Provisional later contracts

Routes below are relative to `/api/v1`. JSON unless SSE. Authenticated operations enforce individual account ownership. Use a stable error envelope such as `{"error":{"code":"...","message":"...","request_id":"..."}}`. Never expose provider credentials or stack traces.
| Method | Route | Result |
|---|---|---|
| GET | /connections | 200 sanitized connections |
| GET | /connections/google/authorize | redirect to integration consent |
| GET | /connections/google/callback | validate integration state and bind grant to signed-in owner |
| DELETE | /connections/{id} | 204 disconnect |
| POST | /conversations | 201 conversation |
| GET | /conversations | 200 paginated list |
| GET | /conversations/{id}/messages | 200 paginated messages |
| POST | /agent/runs | 202 run ID; body conversation_id, text; idempotency header |
| GET | /agent/runs/{id} | 200 current status |
| GET | /agent/runs/{id}/events | SSE with event IDs and reconnect support |
| POST | /agent/runs/{id}/cancel | 200 with cancelled status if dispatch has not started; 409 if dispatch already owns the outcome |
| GET | /approvals/{id} | 200 authorized immutable preview, payload version/hash, status and expiry |
| POST | /approvals/{id}/approve | 202 resume after validating the submitted preview hash against the stored payload binding |
| POST | /approvals/{id}/reject | 200 rejected |

Use 401 for unauthenticated requests, 403 for disallowed actions, 404 for absent or inaccessible resources, 409 for conflicts or stale approvals, 422 for invalid input, 429 for throttling, and 503 for dependency unavailability. Reject a reused run idempotency key with different input. Once dispatch intent is recorded, clients query run state for provider confirmation or uncertainty. Reconnect SSE with `Last-Event-ID` and reload current run state if the cursor is too old.

Use same-origin requests with an opaque HttpOnly session cookie and CSRF protection on mutations. Keep the login and integration OAuth flows distinct. Finalize exact OpenAPI schemas as each milestone starts.
