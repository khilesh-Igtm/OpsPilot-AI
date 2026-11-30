# Asynchronous PostgreSQL access and transaction ownership

Status: accepted for Phase 1.3.1.

## Decision

Use SQLAlchemy 2.0 typed mappings and its async engine over Psycopg 3. Use the binary driver distribution for matching development and CI installs without an additional libpq build toolchain. uv locks these dependencies. SQLAlchemy owns the API connection pool. Each process with a configured database creates one lazy engine at startup and disposes it at shutdown.

A request or unit of work takes a fresh AsyncSession. Each concurrent task needs its own session. Services and units of work choose transaction scope and commit or roll back. Repositories accept typed inputs, execute SQL, and flush pending writes when callers need the persisted values or a constraint result.

Alembic uses the same driver and settings with a synchronous, unpooled connection. An operator or CI invokes it explicitly. The readiness probe checks connectivity independently of liveness and migration compatibility.

For the Google-only milestone, store the verified issuer's subject in unique `users.google_sub`. This replaces the provisional issuer and subject pair. Continue to verify the issuer and other required claims when authentication is implemented. Introducing another issuer would call for a separate external identities model and an explicit account-linking policy.

## Alternatives

A synchronous runtime ORM is simpler for exclusively synchronous handlers. The async engine fits FastAPI's async routes and later workflows with concurrent I/O. Raw Psycopg SQL would give finer query control and require more manual mapping and unit-of-work code. A driver-managed pool would duplicate resources already managed by SQLAlchemy. Async migrations are possible through Alembic's sync bridge. A synchronous migration command is easier to run and inspect as an independent process.

## Consequences

Size the pool per process and budget the sum across workers. Keep transactions short and finish them before model or external provider I/O. SQLAlchemy updates `updated_at` when it emits an UPDATE on the mapped table. Direct SQL callers must set the timestamp explicitly. PostgreSQL arbitrates concurrent identity inserts. A future provisioning service must roll back a failed transaction before re-reading by the verified subject.
