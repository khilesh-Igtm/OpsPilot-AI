# API contracts

## Dashboard

- `GET /api/v1/dashboard` returns retained execution counts, pending approval counts, completed counts and up to five recent executions.
- `GET /api/v1/dashboard/executions` accepts `source`, `status`, `workflow`, `limit` and `offset`. `GET /api/v1/dashboard/audit` accepts `limit` and `offset`. Both lists default to 20 results, cap each page at 50 and return `next_offset` when another page is available. The maximum offset is 5,000.
- `GET /api/v1/dashboard/executions/{source}/{id}` returns one execution, bounded tool metadata and up to 50 associated events. Supported sources are `workspace`, `agent` and `approval`. Foreign or expired execution IDs return 404.
- All routes require an authenticated owner and return private, non-cacheable data. An unavailable database returns a sanitized 503. The existing approval API handles all decisions.

## Workspace voice commands

Voice and typed commands use the existing `POST /api/v1/gmail/workflows` and `POST /api/v1/calendar/workflows` JSON contracts. Only supported structured read or proposal actions are sent. Successful responses may include `Server-Timing: workspace;dur=<milliseconds>`. The same-origin proxy forwards only that numeric metric. Separate speech endpoints use the same-origin proxy. GET `/api/v1/speech/status` returns `{enabled, synthetic_only}` for an authenticated session. POST `/api/v1/speech/transcribe` accepts at most 480,044 bytes of mono 16 kHz PCM WAV and returns `{text}` up to 240 characters. POST `/api/v1/speech/synthesize` accepts only `{cue}` from the approved outcome set and returns bounded `audio/wav`. Both POSTs require exact Origin and session-bound CSRF. Responses use no-store and successful speech calls include a numeric `speech` timing. The voice surface cannot authorize a mutation.

## Workspace approvals

- GET /api/v1/approvals lists the caller’s cards. POST /api/v1/approvals accepts one typed Gmail action, one typed Calendar action, or one of each. Each action receives independent approval within the same server-generated run.
- POST /api/v1/approvals/{approval_id}/decision accepts approve, edit, reject or reconcile with the reviewed version and digest. Approve requires confirm=true. Edit accepts a replacement action of the original kind. All routes authenticate and return no-store. POST requires exact Origin and CSRF.
- Workspace incremental consent adds gmail_send and calendar_write behind the dedicated live test gate. [Approval data and outcomes](APPROVALS_SETUP.md)

## Calendar workflow API

- `POST /api/connections/google/authorize/calendar_events` starts the incremental upgrade. Workspace status exposes `calendar_events` and `calendar_agent_enabled`. Availability keeps its separate `calendar` flag.
- `POST /api/v1/calendar/workflows` requires an authenticated session, exact Origin, and the session CSRF proof. Actions are `day`, `week`, `upcoming`, `event`, `availability`, `conflicts`, `slots`, `proposal`, and `email_proposal`. Include an IANA `zone`, a `day` except for `event`, and an event or message `target` as appropriate. Conflict checks take `start` in local HH:MM. `minutes` accepts 15–120. Only Gmail proposals accept `confirm_window`.
- Results include event summaries, known busy intervals, positively verified candidate slots, conflict or ambiguity status, and a nullable local proposal. Responses are private and use no-store. Scope and provider denials, reconnect, rate limits, unavailable calendars, and invalid local time have sanitized codes. See [Calendar setup](CALENDAR_SETUP.md).

## Gmail workflow API

- `POST /api/connections/google/authorize/gmail_readonly` initiates incremental consent when Gmail workflows are enabled. Workspace status adds `gmail_readonly` and `gmail_agent_enabled` booleans. Existing Gmail Metadata and Calendar permission fields remain.
- `POST /api/v1/gmail/workflows` accepts session authentication, the exact configured Origin and the session CSRF proof. JSON accepts `action` with `unread`, `search`, `message`, `thread`, `follow_ups` or `draft`. Only `search` requires `query`. Actions `message`, `thread` and `draft` require a Gmail resource ID in `target`. Other fields are forbidden. The maximum request body is 1,024 bytes.
- A private, non-cacheable success contains `items`, `partial` and nullable `draft`. Evidence includes message ID, thread ID when available, provider timestamp when available, subject, excerpt, inferred direction, Gmail flags and an advisory recommendation. No identities, credentials or per-client account selection are accepted.
- Errors use sanitized `detail.code` values in FastAPI. The same-origin proxy returns `status` and a known `code` or null. Key responses include 401 for sign-in, 403 for scope or policy denial, 404 for unavailable resources, 409 for reconnect or a busy grant, 429 for throttling, 502 for unusable provider data, 503 for disabled or unavailable service, and 504 for a read deadline. See [Gmail setup](GMAIL_SETUP.md) for detailed behavior.

## Phase 1.2

FastAPI `GET /health` returns HTTP 200 and `{"status":"ok"}` when the API process is responding. It makes no database or provider checks. The browser calls Next.js `GET /api/health` on the web origin. The route verifies the upstream liveness response and returns HTTP 503 with `{"status":"unavailable"}` on a timeout, connection failure, unsuccessful status, or invalid response. The proxy response is non-cacheable.

## Phase 1.3.1

FastAPI `GET /ready` performs a bounded PostgreSQL `SELECT 1`. It returns HTTP 200 with `{"status":"ok"}` on success, HTTP 503 with `{"status":"timeout"}` when the probe deadline expires, and HTTP 503 with `{"status":"unavailable"}` when PostgreSQL is unconfigured or unreachable. A successful probe establishes connectivity only. Use Alembic to check the current schema revision and drift.

Next.js `GET /api/ready` validates the upstream response and also reports proxy deadline expiry as a timeout. Both direct probes and both same-origin proxies send `Cache-Control: no-store`. The users repository has no public routes.

## Authentication and session contract

| Method and route | Access | Success or redirect |
|---|---|---|
| `GET /api/auth/google/login` | Public | 303 to Google with a ten-minute browser-binding cookie |
| `GET /api/auth/google/callback` | Public, flow-bound | 303 to the fixed account route or an allowlisted error page |
| `GET /api/auth/me` | Active session | 200 with `user: {id, email, display_name}`, `csrf_token`, and `X-Session-Activity-Interval` response header |
| `GET /api/auth/sessions` | Active session, owner-scoped | 200 array with `id`, `created_at`, `last_activity_at`, `expires_at`, and `current` |
| `DELETE /api/auth/sessions/{session_id}` | Active session, owner-scoped mutation | 204 for an owned session, including an already-revoked one. Clears the cookie if it revokes the calling session |
| `POST /api/auth/logout-all` | Active session, owner-scoped mutation | 204, revoking the caller's sessions and clearing the current cookie |
| `POST /api/auth/activity` | Active session, owner-scoped mutation | 204. Writes are throttled and leave absolute expiry fixed |
| `POST /api/auth/logout` | Exact Origin, CSRF proof when the session is active | 204 and cookie removal. Idempotent after revocation |

Protected calls return `401` for missing, invalid, expired, or revoked sessions and inactive or deleted accounts. Mutations require the exact configured Origin and the session-bound `X-CSRF-Token` obtained from `/me`. A failed proof returns `403`. Unknown, malformed, and foreign resource selectors return `404`. Authentication storage errors return a sanitized `503`. Session reads leave idle expiry untouched.

Direct FastAPI probe, documentation, and OpenAPI routes are public. The frontend exposes public `/`, guest-only `/sign-in`, protected `/account`, and the allowlisted same-origin API routes. FastAPI applies the access policy on both direct and proxied requests. The proxy forwards only cookies, Origin, and CSRF proof as application request headers. It returns allowlisted error messages, ignores cookies from upstream errors, and uses `Cache-Control: private, no-store`. Proxy transport failure or unexpected status returns a sanitized `503` with `code: network` or `code: malformed`. The browser also validates the shape of successful identity responses.

FastAPI's callback redirects to the configured origin at `/account` or `/?auth=denied|invalid|unavailable`. Next.js maps those to the local account page with a temporary notification marker or to `/sign-in` with the recognized error. The only supported return destination is the exact path `/account`. Other inputs fall back to that path. Neither the return input nor the notification marker establishes identity. See the [release runbook](AUTH_RELEASE_RUNBOOK.md) for deployment and maintenance.

## Text generation

`POST /api/v1/llm/generate` accepts only `{"prompt":"..."}` as JSON. It requires an active session cookie, exact frontend Origin, and session-bound `X-CSRF-Token` from `/api/auth/me`. The body has a 64 KiB cap and a five-second read deadline. The prompt must contain non-whitespace text and fit within 8,000 characters before trimming. The operator controls the model and output limit.

A successful response returns `text`, nullable `finish_reason`, and nullable `usage`. Usage fields are `input_tokens`, `output_tokens`, `total_tokens`, and `thinking_tokens`, each nullable if the provider omitted it. A `MAX_TOKENS` finish can represent partial output. The response is non-cacheable.

Authentication errors retain the existing `401`, `403`, and auth-storage `503` contracts. Generation errors use `{"detail":{"code":"...","message":"..."}}`. An incomplete or slow body returns `400` or `408`, an oversized body returns `413`, and an unsupported media type returns `415`. Invalid input and provider safety blocks return `422` with distinct codes. A local rate limit or provider quota returns `429` with distinct codes. At local capacity the endpoint returns `503 generation_busy`. Both local limits include `Retry-After`. A provider timeout returns `504`. Disabled or inaccessible configuration and unavailable provider requests return `503`. Empty, rejected, or malformed provider responses return a sanitized `502`.

The service uses provider-neutral failure categories internally. The Phase 2.1 `gemini_*` and `generation_*` codes remain the browser and API contract. Transient failures that exhaust retries, ambiguous transport failures, and unexpected provider failures all use `503 gemini_unavailable`. See [Gemini setup](GEMINI_SETUP.md) for configuration and the opt-in smoke test.

## Text generation with read-only tools

`POST /api/v1/llm/tools/generate` uses the text route's authentication, exact Origin, CSRF proof, JSON prompt limits and no-store response policy. The service shares rate and concurrency limits with the text route. It exposes `get_current_time` in UTC and `calculate` for bounded addition, subtraction, multiplication and division. The request accepts only the prompt.

A successful response returns final `text`, nullable `finish_reason` and final-call `usage`, plus an ordered `tools_executed` array of names. The array may be empty if the model answers directly. Arguments, tool outputs, call IDs and intermediate model turns stay inside the run.

The backend completes every accepted operation before returning success and includes only completed tools in `tools_executed`. Token-truncated final text returns `422 tool_budget_exhausted` instead of a successful tool response. A token-truncated tool proposal is invalid. A normal final answer only establishes that the graph completed, since the model can omit a step implied by free-form input. The text-only endpoint retains its partial output behavior.

The route uses the same sanitized generation failures as the text route. Tool-specific errors are `502 tool_invalid_call`, `502 tool_denied`, `422 tool_invalid_arguments`, `502 tool_execution_failed`, `504 tool_timeout`, and `422 tool_budget_exhausted`. The budget error also covers the internal graph step ceiling. An overall deadline returns `504 gemini_timeout`. A batch rejected during preflight executes none of its calls. A runtime tool failure ends the run and may follow earlier completed read-only calls. Correctable domain errors such as division by zero return `tool_invalid_arguments`. The caller can correct the request and submit a new run. The backend neither retries the tool nor accepts partial execution as a successful response. Internal cumulative usage stays within the request and the response continues to show final-call usage.

## Persistent read-only tool runs

Persistent responses are private and non-cacheable. Configure a checkpoint encryption key to enable the routes.

| Method and path | Access | Result |
|---|---|---|
| `POST /api/v1/llm/runs` | Owner session, exact Origin and CSRF | `201` creates a ready run from the same JSON prompt contract |
| `GET /api/v1/llm/runs/{id}` | Owner session | `200` with status, mode, timestamps and any final result |
| `POST /api/v1/llm/runs/{id}/resume` | Owner session, exact Origin and CSRF | Starts or resumes synchronously within the original execution deadline |
| `DELETE /api/v1/llm/runs/{id}` | Owner session, exact Origin and CSRF | `204` deletes an unclaimed run and checkpoint |

The API exposes the server-generated run ID. It accepts no thread configuration, owner override or client mode. Missing and foreign runs return `404`. A claimed, terminal or incompatible run returns `409` on resume. An interrupted in-flight operation can leave terminal status `uncertain`. Storage failures return sanitized `503` responses. Existing generation errors apply during execution. The account limit is 20 retained runs. The status endpoint hides expired runs pending cleanup.

Demo text carries a `[demo]` prefix and the ephemeral generation routes add the success header `X-OpsPilot-Mode: demo`. Persistent responses expose the stored mode. Unsupported demo prompts return `422 demo_unsupported`.

## Google Workspace permissions

| Method and path | Access | Success |
|---|---|---|
| `GET /api/connections/google` | Active session | `200` with `status`, `gmail`, and `calendar` |
| `POST /api/connections/google/authorize/{gmail|calendar}` | Active session, exact Origin, CSRF | `200` with Google's consent URL |
| `GET /api/connections/google/callback` | Original active session, single-use state | `303` to a fixed account page with an allowlisted outcome |
| `DELETE /api/connections/google` | Active session, exact Origin, CSRF | `204` after revocation or if already disconnected |

Responses are non-cacheable. Status is one of `unconfigured`, `disconnected`, `connected`, `reconnect` or `revoking`. A status request revalidates a connected grant with one Google refresh, even if the cached access token has time remaining. Google rejection or loss of required scopes returns `reconnect` with both capabilities disabled. A conflicting in-flight operation returns `409`. A temporary upstream failure returns `503` with a fixed diagnostic and preserves the stored grant for retry. Failed remote revocation leaves both capabilities disabled and permits retry. Access and refresh tokens stay server-side.

## Provisional later contracts

Routes below are relative to `/api/v1`. JSON unless SSE. Authenticated operations enforce individual account ownership. Use a stable error envelope such as `{"error":{"code":"...","message":"...","request_id":"..."}}`. Never expose provider credentials or stack traces.
| Method | Route | Result |
|---|---|---|
| GET | /connections | 200 sanitized connections |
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
