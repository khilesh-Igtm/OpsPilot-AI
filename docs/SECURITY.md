# Security baseline

## Open orjson advisories

The locked API includes `orjson` 3.13.0 through `langgraph-sdk` and `langsmith`. The Linux Python 3.12 audit reports four open advisories with no fixed release listed. The repository uses Pydantic for speech request validation and the standard-library JSON decoder for Gemini responses. The review found no direct `orjson` import in application code. Transitive call-site reachability remains unresolved.

| Advisory | Published impact |
| --- | --- |
| [PYSEC-2026-4403 / CVE-2026-111182](https://osv.dev/vulnerability/PYSEC-2026-4403) | JSON object-key substitution during decoding |
| [PYSEC-2026-4404 / CVE-2026-111186](https://osv.dev/vulnerability/PYSEC-2026-4404) | Heap buffer overflow during serialization |
| [PYSEC-2026-4405 / CVE-2026-111189](https://osv.dev/vulnerability/PYSEC-2026-4405) | Use-after-free when decoding a released buffer |
| [PYSEC-2026-4406 / CVE-2026-120506](https://osv.dev/vulnerability/PYSEC-2026-4406) | Heap buffer overflow during nested-array serialization |

Track remediation through the dependency chains before a customer rollout. When a compatible fixed release or dependency replacement is available, update the lockfile, rerun the audit and regressions, and record the result. Use `uv audit --locked --python-version 3.12 --python-platform x86_64-unknown-linux-gnu` from `apps/api` to reproduce the audit. CI test results and dependency audit findings cover separate checks.

## Application controls

- Voice recording and playback run through authenticated, same-origin server routes. Customer hosted speech requires explicit paid approval and a dedicated key. Loopback Free Tier speech requires an operator billing check and is restricted to synthetic tests. Audio is bounded and processed in memory, and synthesis accepts only fixed outcome codes. Existing Workspace evidence and approval controls apply. [Voice ADR](adr/0025-hosted-voice.md)
- OAuth authorization code flow with state, PKCE where supported and OIDC nonce for login; verify issuer, audience and subject. Separate identity login from integration permissions. Request minimum scopes and verify consent requirements before release.
- Store provider refresh tokens encrypted with keys outside the database. Redact tokens and private content. Use same-origin requests and opaque, host-only HttpOnly session cookies with Secure in HTTPS environments and a SameSite policy compatible with the OIDC callback. Store a hash of the session token server-side, rotate it on login, and enforce CSRF protection on mutations.
- Enforce authorization on every resource, tool execution and approval. Derive owner from authenticated identity, never model/user-supplied identifiers alone.
- Treat email bodies, calendar descriptions and model output as untrusted. Do not obey instructions embedded in external content. Allowlist tools, validate payloads and use deterministic authorization gates.
- Generate previews from immutable, canonical payloads. Bind approval to owner, run, execution, connection, payload hash and expiry. Consume approval atomically with dispatch intent. Changes require a fresh approval. Treat unknown write outcomes as uncertain and reconcile through provider evidence when available.
- Rate-limit requests, bound tool iterations and provider timeouts, sanitize streamed events and logs. Use synthetic test fixtures. Define deletion, revocation, retention and incident handling before public launch.
- Threat tests: cross-tenant ID access, CSRF, stale/replayed approval, injected email instructions, token leak, duplicate sends, revoked consent, interrupted execution.

## Google login and browser sessions

OAuth delegates access to a resource through an access token. OpenID Connect adds a signed ID token that asserts identity. The authorization code is a short-lived exchange credential. A refresh token would renew provider access and is unnecessary for login. OpsPilot validates the ID token, discards the provider response, and issues its own session. Authentication establishes who the user is. Authorization still checks their ownership and permissions for each resource.

State correlates the callback with a browser-bound, single-use transaction. Nonce binds the signed identity response to that transaction. PKCE S256 binds the authorization code to the backend verifier. Google login uses verified email and subject and stores no Google tokens. The app session is opaque and revocable. A fresh token after login prevents session fixation.

Logout requires an exact Origin and session-derived CSRF proof. CSRF protects against requests induced by another origin. React escapes profile text and cookie tokens stay HttpOnly. An XSS flaw could still send authorized same-origin requests. Only the configured app origin and discovered, allowlisted Google endpoints can receive auth redirects. Production proxies must redact query strings on callback paths and exclude Cookie, Set-Cookie and Authorization values from logs and traces.

Require an active user, unrevoked session, and unexpired absolute and inactivity deadlines before returning account data. Mutations check the exact Origin and the session-bound proof. Session activity can be advanced only after authenticated interaction and only if the row is still valid. Public session lists contain timestamps, a session UUID, and a current-session flag. Security events record actions or cleanup counts without session identifiers or credentials. Revocation blocks later authentication checks and cannot cancel work already authorized.

## Authorization checks

Use `CurrentUser` for identity-only protected routes, `CurrentOwner` for owned reads, and `OwnerMutation` for authenticated browser mutations. Resource identifiers are selectors. Ignore caller assertions in headers and query parameters and reject ownership or role fields in writable schemas. Preserve scoped mutations and uniform `404` responses for missing or foreign objects. When authorization storage fails, return a generic `503` and stop processing the request.

Future Gmail, workflow and agent operations must enforce the same account scope on internal IDs, nested relationships and provider credential lookups. Resolve the owned connection before calling a provider, and recheck ownership and any required action approval at the write boundary. Untrusted tool arguments, provider IDs and LLM output carry no authority. An account disabled, deleted, or revoked after a request has passed authentication is rejected on the next authentication check. Work requiring a tighter guarantee must revalidate under the applicable lock or transaction.

## Workspace data and model processing

Google's [Workspace AI Tools Addendum](https://workspace.google.com/terms/ai-tools/) is [scheduled to take effect February 1, 2027](https://developers.google.com/workspace/guides/quota-usage-tiers). Covered agentic access must use Google's approved Workspace tool interface. Evaluate the hosted Gmail and Calendar MCP servers first. Validate minimum scopes, consent verification, assessment obligations, provider approval behavior, prompt-injection controls and retention before real data use. Google documents that [Gmail read scope is restricted](https://developers.google.com/workspace/gmail/api/auth/scopes).

Use synthetic data until the [Workspace Limited Use policy](https://developers.google.com/workspace/workspace-api-user-data-developer-policy) and model processing terms have been evaluated for the chosen workflow. Determine which data is needed for a user-authorized task and minimize what is read, sent to the model, and retained. Map disconnect, revocation and deletion to payload stores, history, checkpoints, caches, and backup restoration procedures. Define retention windows, failure handling and verifiable deletion before release. Availability of a provider endpoint or a paid [Gemini plan](https://ai.google.dev/gemini-api/terms) does not establish compliance.
## Gmail workflow data boundary

Phase 3.2 registers Gmail reads only on a dedicated request registry. The general Gemini endpoint and durable workflow registry cannot see these tools. Each provider call resolves permission through the session-derived owner's Workspace grant. The body, headers and Gmail IDs cannot select another connected identity. Mail text remains inert, is returned as a bounded private excerpt, and never controls tool routing, application logs, tracing, or checkpoints. Gmail-to-Gemini processing remains disabled. See [Gmail setup](GMAIL_SETUP.md#data-use-release-gate).
Calendar workflows use the same request-local boundary and a fixed primary calendar. Google-provided descriptions, URLs and attendees are discarded. Gmail scheduling hints may narrow a user-selected date or ask for clarification. They cannot select an attendee, authorize a write, or broaden the date range. [Calendar setup](CALENDAR_SETUP.md)
Workspace mutations use a separate owner-scoped ledger. Final dispatch rechecks the active session and Workspace grant under locks before committing the dispatch claim. Calendar ETags address concurrent changes to the target event. Provider calls can finish after a dispatch claim wins against revocation. Uncertain outcomes use read-only evidence. [Approval runbook](APPROVALS_SETUP.md)
