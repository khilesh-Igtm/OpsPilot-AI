# Relational persistence

Status: accepted

## Decision
PostgreSQL in Compose for Phase 1.2. Phase 1.3.1 adds SQLAlchemy and Alembic. See [ADR 0009](0009-async-database-access.md) for the access and transaction design.

## Alternatives
Document or vector databases do not directly address core transactional relationships.

## Consequences
Use schema migrations; add retrieval infrastructure only when needed.
