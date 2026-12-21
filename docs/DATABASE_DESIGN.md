# Database design

Revision `0009_workspace_activity` adds owner-scoped metadata for Gmail and Calendar reads. It stores workflow, outcome, elapsed milliseconds and bounded tool name/status pairs. An owner foreign key cascades on deletion. Time indexes support the seven-day retention window and bounded cleanup. [Dashboard operations](DASHBOARD.md)

## Implemented in Phase 3.1

Revision `0005_workspace_grants` adds one Workspace grant and at most one pending consent per owner. Grants hold capability flags, access expiry, a fenced claim, and AES-GCM ciphertext. Disconnect keeps a credential-free row so stale callbacks cannot reattach their grant. Consent rows hold a state hash, encrypted PKCE verifier, nonce, initiating session ID, grant version and ten-minute expiry. Owner deletion cascades to both tables, and session deletion cascades to pending consent. Downgrading removes both tables. See [Workspace setup](WORKSPACE_SETUP.md) for remote revocation and retention considerations.

## Implemented in Phase 2.6

Revision `0004_workflow_runs` adds owner-scoped runs with distinct run and unique thread UUIDs, mode, status, state version, timestamps, expiry and a fenced execution claim. The same row holds the latest encrypted checkpoint and is cascade-deleted with its owner. The index on expiration supports bounded maintenance. Downgrading removes the runs table and its checkpoints.

## Implemented in Phase 1.3.1

The first revision creates `users`. PostgreSQL uses these columns and constraints.

| Column | Type | Nullability and default |
|---|---|---|
| `id` | UUID | Required primary key. SQLAlchemy generates UUID4 on insert. |
| `google_sub` | varchar(255) | Required and unique, with a nonblank check. |
| `email` | varchar(320) | Required, with a nonblank check. |
| `email_verified` | boolean | Required, database default `false`. |
| `display_name` | varchar(255) | Nullable. |
| `avatar_url` | text | Nullable. |
| `is_active` | boolean | Required, database default `true`. |
| `created_at` | timestamptz | Required, database default `now()`. |
| `updated_at` | timestamptz | Required, database default `now()`. SQLAlchemy uses `statement_timestamp()` on updates it emits. |

The Google-only identity boundary replaces the provisional `(issuer, subject)` pair with `google_sub`. The later login flow must verify the Google issuer and all required claims before calling the repository. Email may change and can repeat across users. Account resolution and linking use the verified subject. The primary and unique constraints supply their own indexes.

PostgreSQL stores timestamp instants and returns them with the session's time-zone offset. Direct SQL updates must set `updated_at` explicitly. A profile update that produces no SQL UPDATE keeps the timestamp. The initial migration installs no timestamp trigger.

`UserRepository` flushes changes within a caller-owned transaction. Lookups and updates return `None` for a missing user. `upsert_google` uses PostgreSQL ON CONFLICT on `google_sub` and updates only active users. PostgreSQL arbitrates concurrent provisioners.

## Implemented in Phase 1.3.2

Revision `0002_auth_sessions` adds two tables. All times are timezone-aware.

| Table | Fields and constraints |
|---|---|
| `oauth_transactions` | `state_hash` primary key, `browser_hash`, `nonce`, `verifier`, and indexed `expires_at`. Atomic DELETE RETURNING consumes a valid state and browser binding. |
| `sessions` | UUID primary key, indexed `user_id` foreign key with cascade delete, unique `token_hash`, `created_at`, indexed `expires_at`, nullable `revoked_at`, and an expiry-after-creation check. |

Browser session tokens, authorization codes, and Google tokens are absent from these tables. The short-lived PKCE verifier is server-side and removed on consumption or expiry cleanup. Both tables are removed on downgrade to revision 0001, which preserves existing users.

## Implemented in Phase 1.3.3

Revision `0003_session_activity` adds required, indexed `sessions.last_activity_at` as `timestamptz`. It backfills from `created_at` and constrains activity to the half-open interval from creation through absolute expiry. Existing rows and deadlines are preserved. Downgrade removes the activity field, its constraint and index.

Absolute and idle expiry are strict. A session whose deadline equals the evaluation time is already expired. The cleanup command removes up to one batch of sessions whose absolute expiry, idle expiry, or revocation reached the retention cutoff, and one batch of expired OAuth transactions. Its candidate locks use SKIP LOCKED to avoid waiting on rows being changed by another transaction.

## Resource ownership

The existing `sessions.user_id` is required, indexed and references `users.id` with cascading deletion. The authorization milestone adds no schema revision. The session repository uses `OwnerScope.owns()` in SELECTs, locks, and UPDATEs.

For future Gmail, workflow and agent resources, persist a required owner relationship backed by a foreign key and index for ownership lookups, or derive ownership from a required parent relationship. Stamp the owner from the validated scope on creation. For child creation, validate the parent with a scoped lookup and a lock that stabilizes the relationship, or insert from a scoped parent SELECT in one statement. Scope detail reads and listings before applying pagination. Place identity and ownership in the same UPDATE or DELETE, using a scoped join or EXISTS against the owning parent when necessary. For ownership derived from a mutable parent, coordinate locking and revalidation with ownership changes. Use explicit writable-field schemas and return only approved public fields. Add PostgreSQL isolation tests per resource as it ships.

## Provisional later tables

All identifiers are UUID unless otherwise justified. Use timezone-aware timestamps and enforce constraints through migrations.
| Table | Key fields |
|---|---|
| oauth_connections | id, user_id, provider, provider_subject, encrypted_token_data, scopes, status, expires_at |
| conversations | id, user_id, title, created_at |
| messages | id, conversation_id, role, content, created_at |
| agent_runs | id, conversation_id, input_message_id, status, lease_until, claim_token, idempotency_key, created_at, updated_at |
| tool_executions | id, run_id, connection_id, tool_name, payload_version, encrypted_payload, payload_hash, idempotency_key, status, dispatch_recorded_at, provider_reference, redacted_result |
| approvals | id, run_id, tool_execution_id, payload_hash, status, expires_at, decided_at |
| run_events | id, run_id, sequence, event_type, sanitized_payload; unique run_id+sequence |

Individual users own sessions, connections and conversations. Conversations own messages and runs. Runs own executions, approvals and events. Use owner-scoped repository queries and constraints to ensure a run's input message belongs to its conversation, an execution uses a connection owned by the same user, and an approval references an execution of the same run. The exact constraints and migration SQL are deferred to the schema milestone.

Index foreign keys and run status/lease. Scope run-request idempotency keys to the owner and execution idempotency keys to the run as appropriate. Require the current claim token on state updates and dispatch decisions. Consume approval and record dispatch intent atomically. Keep approved payload fields immutable and encrypt short-lived payloads. A new version creates a new proposal and approval.

Track provider data provenance so deletion can reach the primary store, payloads, checkpoints, derived history, events and caches. Define how backups expire and how deletion is reapplied before restoring data to service. Store minimal audit metadata subject to the applicable policy. Keep orchestration checkpoints separate if LangGraph is selected. Phase 1.2 provisions an empty application database.
## Workspace approval ledger

Migration 0008 adds owner-scoped Workspace approvals and dependent sanitized audit events. The owner and generated run group at most one action per service. Each approval has a revision, payload digest, grant version, expiry, and execution lease. Encrypted preview and interrupt data use separate authenticated contexts. User deletion cascades to approvals and audit rows. See [the approval state machine](APPROVALS_SETUP.md#request-flow-and-state-machine).
