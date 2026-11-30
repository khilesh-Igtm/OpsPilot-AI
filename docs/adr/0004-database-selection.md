# Relational persistence

Status: proposed

## Decision
PostgreSQL with SQLAlchemy and Alembic.

## Alternatives
Document or vector databases do not directly address core transactional relationships.

## Consequences
Use schema migrations; add retrieval infrastructure only when needed.
