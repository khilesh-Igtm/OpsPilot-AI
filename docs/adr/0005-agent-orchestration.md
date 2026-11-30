# Agent orchestration

Status: proposed pending prototype

## Decision
Prototype LangGraph with durable checkpoints and typed adapters using synthetic fixtures. Retain authoritative execution, ownership and approval state in OpsPilot's PostgreSQL tables.

## Alternatives
Direct model calls or custom state machine could be simpler for single-step flows.

## Consequences
Adopt the framework if the prototype demonstrates clear gains for resumable multi-step workflows. Test restart, replay, interruption and cleanup of stored provider data before adopting its persistence adapter.
