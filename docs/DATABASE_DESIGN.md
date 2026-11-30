# Database design — provisional
All identifiers UUID unless otherwise justified; timestamps UTC. Foreign keys and indexes enforced by migrations.
| Table | Key fields |
|---|---|
| users | id, issuer, subject, email, created_at; unique issuer+subject |
| sessions | id, user_id, token_hash, expires_at, revoked_at |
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
