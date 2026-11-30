# Approval gates

Status: accepted for later implementation

## Decision
Require payload-bound, expiring, one-time approval for external writes. Render the approval view from a versioned immutable payload. The binding includes owner, run, execution, connection, payload hash and expiry. Require the displayed hash on approval and generate a new proposal after any edit. Persist cancellation and dispatch intent with an atomic decision about which wins.

## Alternatives
Fully autonomous execution creates unacceptable risk; approving every read creates friction.

## Consequences
Durable approvals and reconciliation add complexity but protect users.
