# PostgreSQL executor and write recovery

Status: accepted direction for the agent phase.

## Decision

Claim durable run records in PostgreSQL with an expiring lease and a monotonically advancing claim token. Require an active lease and current token for worker transitions and dispatch intent. A run with a recorded dispatch intent must be reconciled after interruption instead of being reclaimed for a new send.

Serialize cancellation, approval consumption and dispatch intent using database transactions. Cancellation can prevent dispatch only while no dispatch intent exists. Record write uncertainty when provider acceptance is unknown and reconcile using transport-specific evidence. A missing or delayed confirmation alone cannot prove that the effect did not happen.

## Alternatives

In-process tasks lose execution state across crashes. A dedicated queue may improve throughput but adds infrastructure and still requires a durable side-effect ledger. The PostgreSQL approach keeps application decisions and claims transactional with the service's current persistence choice.

## Consequences

Handle claim expiration, stale workers, crash windows, duplicate delivery and contention in synthetic tests. No database transaction remains open during provider I/O. Exactly-once effects depend on provider capabilities, and an uncertain action can require user review.
