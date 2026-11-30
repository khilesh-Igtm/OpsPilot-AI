# API contracts — provisional
Base path /api/v1 except /health. JSON unless SSE. Authenticated operations enforce ownership. Use consistent errors: {"error":{"code":"...","message":"...","request_id":"..."}}. Never expose provider credentials or stack traces.
| Method | Route | Result |
|---|---|---|
| GET | /health | 200 process health |
| GET | /auth/google | redirect to login consent |
| GET | /auth/callback | validate OAuth callback; establish session |
| POST | /auth/logout | 204 revoke session |
| GET | /users/me | 200 identity |
| GET | /connections | 200 sanitized connections |
| GET | /connections/google/authorize | redirect to integration consent |
| DELETE | /connections/{id} | 204 disconnect |
| POST | /conversations | 201 conversation |
| GET | /conversations | 200 paginated list |
| GET | /conversations/{id}/messages | 200 paginated messages |
| POST | /agent/runs | 202 run ID; body conversation_id, text; idempotency header |
| GET | /agent/runs/{id} | 200 current status |
| GET | /agent/runs/{id}/events | SSE with event IDs and reconnect support |
| POST | /approvals/{id}/approve | 202 resume; validate exact payload binding |
| POST | /approvals/{id}/reject | 200 rejected |

Errors: 401 unauthenticated, 403 disallowed action, 404 absent/inaccessible owned resource, 409 conflict or stale approval, 422 invalid input, 429 rate limit, 503 dependency unavailable. Mutations require CSRF protection if cookie authenticated. Separate login scopes from integration consent. Exact session transport and OpenAPI schemas to be finalized before implementation.
