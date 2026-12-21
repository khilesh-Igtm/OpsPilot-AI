# Architecture
## Components

Phase 3.6 adds the authenticated dashboard. Its same-origin read proxy exposes owner-scoped execution metadata, approval audit events and aggregate counts. Workspace reads now produce short-lived metadata records. Persistent agent runs and approvals use their existing storage and lifecycle. See [dashboard operations](DASHBOARD.md) and [ADR 0026](adr/0026-dashboard-history.md).

Phase 3.5 captures short recordings in the private Workspace page. FastAPI mediates bounded transcription and playback through a gated speech adapter. A reviewed transcript maps to an existing structured Gmail or Calendar command and uses the same authenticated proxy and request-local LangGraph. Fixed playback cues keep Workspace evidence out of synthesis. The Phase 3.4 exact-payload approval path remains the write boundary. See [voice setup](VOICE_SETUP.md) and [ADR 0025](adr/0025-hosted-voice.md).

Phase 3.4 adds an encrypted Workspace approval ledger and a separate LangGraph review interrupt. The backend dispatch fence consumes the approved binding once. General model tools keep their read-only registry. See [approval setup](APPROVALS_SETUP.md) and [ADR 0024](adr/0024-workspace-approval-ledger.md).

Phase 3.3 adds deterministic Calendar workflows to the same private account surface. Calendar MCP supplies primary event evidence and authenticated-user availability. An optional Gmail handoff reads one message before Calendar lookup. The graph carries completion counts and returns only an owner-visible proposal. See [Calendar setup](CALENDAR_SETUP.md) and [ADR 0023](adr/0023-read-only-calendar-workflows.md).

Phase 3.2 uses Google's hosted Gmail MCP read tools. The same-origin account workflow authenticates through the existing owner and CSRF dependencies, resolves the owner's incremental Workspace grant, and runs the existing LangGraph with deterministic routing and request-local tools. The graph receives completion counts. Email and derived evidence live only in the workflow request and owner response. See [Gmail setup](GMAIL_SETUP.md) and [ADR 0022](adr/0022-read-only-gmail-workflows.md).
OpsPilot is a monorepo. Phase 1.2 uses Next.js App Router, TypeScript, and Tailwind for the host-run web app. FastAPI on Python 3.12 is a modular monolith. Docker Compose runs the API and PostgreSQL. The browser calls same-origin `/api/health`, and the Next.js server forwards a bounded request to FastAPI's `/health`. PostgreSQL readiness is checked independently.

Phase 1.3.1 adds SQLAlchemy async access over Psycopg 3, the users table, and explicit Alembic migrations. Phase 1.3.2 adds Google OIDC and server-side sessions. Every session and resource belongs to an individual account. Phase 2.4 runs read-only tool calls through an in-memory LangGraph graph. A future PostgreSQL-backed executor still needs restart and replay validation. Google Workspace MCP is the preferred Phase 3 candidate for Gmail and Calendar. Redis, Celery, microservices, and shared team workspaces are deferred. Production hosting remains open.

Each configured API process creates one SQLAlchemy engine during lifespan startup. The engine establishes connections on demand and owns the pool. A request or concurrent task takes its own session. Services and units of work own transactions, and session cleanup rolls back pending work. The process disposes its engine on shutdown. The browser independently calls the same-origin `/api/health` and `/api/ready` proxies. FastAPI probes PostgreSQL with a bounded `SELECT 1`. Schema checks run through Alembic.

```mermaid
flowchart TD
 U[User] -->|Same-origin HTTP and SSE| W[Next.js web origin]
 W -->|Internal HTTP| A[FastAPI]
 A --> P[(PostgreSQL)]
 A --> G[LangGraph]
 G --> M[Gemini adapter]
 G --> V[Tool policy and validation]
 V -->|Authorized reads| T[Workspace adapters]
 V --> H[Approval gate]
 H --> T
 T --> E[Gmail and Calendar]
 G --> P
```
## Authentication lifecycle

Phase 1.3.2 introduces Google OIDC and opaque PostgreSQL sessions. A same-origin Next.js proxy allows an explicit set of auth routes. FastAPI commits a browser-bound login transaction before redirecting to Google. On callback it atomically consumes the transaction, exchanges the code with PKCE, and verifies the Google ID token. A separate transaction provisions by verified subject, revokes the incoming application session, and creates a replacement. The account page checks identity server-side before rendering personalized content. Logout enforces Origin and a session-bound CSRF proof.

Phase 1.3.3 adds centralized idle expiry, session listing and revocation, and explicit activity recording. FastAPI loads the user and session together, verifying active ownership and both deadlines. The account UI lists sessions once on load and records genuine visible interactions without polling. Writes recheck session state after locking. Login and logout-all serialize on the account row. A standalone batch command handles retention. See [ADR 0011](adr/0011-session-lifecycle.md).

## Authorization and ownership

FastAPI resolves `CurrentUser` using the opaque cookie and checks its database record, deadlines, revocation and active user. `CurrentOwner` derives a typed `OwnerScope` from that identity. `OwnerMutation` also checks the configured browser Origin and the session-bound CSRF proof. The router passes the scope to the service, which controls transactions and delegates predicates to the repository.

Owned queries include the scope in SQL. Mutations combine target identity and ownership in the same statement. Session creation uses the verified Google account resolved by the OAuth transaction. Next.js serves same-origin routes and account-page redirects for usability, while FastAPI makes the access decision for every protected request.

## Web authentication lifecycle

`/` is public. `/sign-in` redirects authenticated callers to the allowlisted account destination. `/account` checks the session on the server before rendering the client account component. The browser checks the session again through the same-origin proxy before displaying profile data. The server-rendered account response contains no profile or CSRF proof.

The browser rechecks on mount, focus, visibility restore, cached history restore and same-origin session notifications. Invalidating a view hides private content and cancels its pending reads and mutation responses. Login and logout notifications contain one constant message. The receiving tab asks the API for its own current identity. Checks are passive and only the existing rate-limited activity endpoint can extend inactivity expiry.

## Text generation

The FastAPI text endpoint checks the existing session, Origin, and CSRF proof, validates a bounded JSON body, and calls `LLMService` after the identity query completes. The service owns a process-local concurrency slot, deadline, and retry policy around the async `LLMProvider` protocol. Lifespan selects and closes the configured Gemini adapter. The route translates neutral failures to the established HTTP contract. The only returned generation data is normalized text, finish reason, and available usage counts. See the [provider contract ADR](adr/0015-llm-provider-contract.md).

## Tool graph

FastAPI finishes the authentication database work before the LLM service admits the run. The service holds one shared concurrency slot and sets one monotonic deadline across inference, retries and tool execution. At startup the configured service compiles one `StateGraph`. Each invocation starts with fresh typed state and supplies the inference callback through request-local runtime context.

`START` enters `infer`. A final text response or a controlled failure routes to `END`. A response with pending calls routes to `execute`. The tool registry preflights the entire batch against typed schemas and read-only policies. Successful execution appends the ordered assistant turn and correlated results, including opaque Gemini continuation bytes, before routing back to `infer`. Failed execution ends the run. Only the inference call can retry, with the same history and a fresh token reservation. See the [read-only tool calling ADR](adr/0016-read-only-tool-calling.md) and [request-scoped graph ADR](adr/0017-request-scoped-langgraph.md).

Phase 2.5 sends a fixed server instruction on each tool inference. The instruction tells the model to ground claims in completed results, wait for dependencies, and treat user and tool content as untrusted. Gemini receives it through its system instruction field. The registry remains the execution authority.

An operation ledger records proposed calls from batches within budget, completed calls and identifiable call failures. Distinct IDs allow repeated operations, while either a repeated ID or a failed preflight rejects the batch before any handler runs. Independent calls can share a batch and still execute sequentially. Dependent calls use results from earlier batches. An execution error stops the run and leaves later operations unexecuted. A token-truncated final turn or unresolved operation prevents successful completion. A normal model stop establishes that the graph finished its accepted operations, while semantic completeness for the user's request remains unverified. See [ADR 0018](adr/0018-dependent-read-only-workflows.md).

## Boundaries and lifecycle

Phase 3.1 adds an owner-scoped Google Workspace grant beside Google login. The account page calls the same-origin connections proxy. FastAPI creates a session-bound consent record, redirects the browser through Google, and verifies the returned identity before storing encrypted tokens. The Workspace service checks capability scopes before lending a token to server-side code, refreshes on demand, and fences concurrent exchanges, refreshes and revocations. The Phase 2 agent graph has no path to Workspace data or credentials. See [ADR 0021](adr/0021-workspace-authorization.md).

Phase 2.7 evaluates the existing provider and graph boundaries with a fixed synthetic dataset. The evaluator observes tool handlers and validates call arguments, order, outputs and terminal behavior. The separate opt-in Gemini lane measures the model's performance on the same positive cases. The PostgreSQL suite kills a subprocess at controlled boundaries and uses a fresh process for recovery. See the [Phase 2 release checklist](PHASE_2_VERIFICATION.md) and [ADR 0020](adr/0020-agent-evaluation.md).

Phase 2.6 adds opt-in persistent runs beside the ephemeral generation routes. An async LangGraph checkpointer uses the SQLAlchemy pool and retains the latest committed boundary as authenticated ciphertext. Before a node runs, a short transaction records an in-flight marker. A synchronous checkpoint clears it atomically when the node finishes. A restarted worker can restore a safe boundary within the original deadline. A stale claim with an in-flight marker becomes uncertain. Provider and tool calls run outside database checkouts. Demo mode chooses a deterministic provider at startup and shares the graph, registry, and admission policy. See [ADR 0019](adr/0019-postgres-checkpointing-and-demo.md).

The diagram shows the planned system. Thin FastAPI routes validate schemas and delegate to services. Repositories query by authenticated user ownership. Adapters own external I/O. The agent proposes allowlisted tools, and deterministic policy validates arguments, task boundaries, connection ownership and scopes. Provider content is untrusted.

Generate the preview from a versioned, immutable payload. Bind approval to the owner, run, execution, connection, canonical payload hash and expiration. Changes require a new proposal. Approval resumes the existing run. Before dispatch, atomically verify the claim, owner, current connection, cancellation and approval, then consume the approval and record dispatch intent.
## Runtime and recovery
Run states are queued, running, awaiting approval, succeeded, failed, cancelled and uncertain. Claim work with an expiring lease and an advancing claim token. Require the current token for renewals, state transitions and dispatch intent. A worker with an expired or replaced claim must stop. A token protects database transitions and cannot undo an external call already in flight.

Use short transactions for state updates and keep provider calls and approval waits outside them. If a worker loses its claim after dispatch intent was recorded, or a write times out after it may have reached the provider, mark the attempt uncertain and reconcile using provider evidence when available. Avoid automatic resend on an uncertain outcome. Cancellation wins only if it commits before dispatch intent.

SSE carries sanitized sequenced events. Load authoritative run state when an event cursor is too old. Keep owned run records as the source of truth for effects, and keep orchestration checkpoints scoped to the context required for resumption.
## Repository
The application layout is `apps/web`, `apps/api/app/{api,core,db,models,repositories}`, `apps/api/migrations`, `apps/api/tests`, `docs`, and `.github/workflows`. Add domain services, agents, and adapters as their milestones begin.
## Nonfunctional requirements
Tenant isolation, encryption of credentials, structured redacted logging, timeouts and bounded retries, reproducible migrations, explicit dependency locks. Define latency and capacity targets after measurement. Production OAuth consent, scopes, provider policies, deployment cost and browser compatibility remain to be verified.
