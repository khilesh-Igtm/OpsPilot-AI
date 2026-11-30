# Database design — provisional
All identifiers UUID unless otherwise justified; timestamps UTC. Foreign keys and indexes enforced by migrations.
| Table | Key fields |
|---|---|
| users | id, issuer, subject, email, created_at; unique issuer+subject |
| sessions | id, user_id, token_hash, expires_at, revoked_at |
| oauth_connections | id, user_id, provider, provider_subject, encrypted_token_data, scopes, status, expires_at |
| conversations | id, user_id, title, created_at |
| messages | id, conversation_id, role, content, created_at |
| agent_runs | id, conversation_id, input_message_id, status, lease_until, created_at, updated_at |
| tool_executions | id, run_id, tool_name, payload_hash, idempotency_key, status, provider_reference, redacted_result |
| approvals | id, run_id, tool_execution_id, payload_hash, status, expires_at, decided_at |
| run_events | id, run_id, sequence, event_type, sanitized_payload; unique run_id+sequence |

Users own sessions, connections and conversations. Conversations own messages and runs. Runs own executions, approvals and events. LangGraph checkpoint schema managed separately using supported persistence adapter. Index foreign keys and run status/lease; unique idempotency keys scoped to the owner or run. Enforce one-time approval consumption with atomic conditional updates. Establish deletion/retention policy before production; avoid duplicating private provider content unnecessarily. Exact column types, constraints and migration SQL deferred to schema milestone.
