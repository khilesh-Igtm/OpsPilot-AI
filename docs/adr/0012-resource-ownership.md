# Scope resource access to the authenticated account

Status: implemented in Phase 1.3.4.

## Decision

Separate cookie authentication from owner authorization. A protected route resolves an active account and session in FastAPI. An owned route derives an immutable owner scope from the account, and a protected browser mutation also requires the configured Origin and session-bound CSRF proof. The scope travels from the route through the service to the repository. Ownership predicates apply to scoped reads and are part of mutation statements. Creation assigns ownership from the scope or the verified provisioning identity. Services continue to control transactions.

Use the same private 404 response for unknown and foreign IDs. Align accepted UUID syntax with the same-origin proxy. Preserve the established idempotent logout contract with an exact Origin check and CSRF proof when the session is active. Keep account-page guards for navigation and keep FastAPI authoritative on direct and proxied calls.

Session ownership already has a required indexed foreign key with cascading deletion. No migration or production entity is needed. Real PostgreSQL coverage uses two synthetic accounts plus a fixture-only resource and verifies a blocked mutation rechecks the owner after the row changes.

## Alternatives and trade-offs

An unscoped lookup followed by a Python comparison makes missed checks easier and needs locking for a safe write. A typed scope and an atomic predicate make the expected authorization visible in review. This pattern still requires each new repository query to use the scope.

PostgreSQL row-level security could add protection against missed predicates. It would require transaction-local identity propagation across pooled connections, policy design for system jobs, and separate testing. Role or organization policies would add scope beyond the current single-owner resources. Consider those approaches when the product has shared resources or stronger database isolation requirements.

Revocation is checked on each protected request. It does not retroactively cancel work already authorized. Mutations with stronger freshness requirements must recheck under a suitable lock, as logout-all already does.
