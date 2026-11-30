# Relational persistence

Status: accepted

## Decision
PostgreSQL in Compose for Phase 1.2. Add SQLAlchemy and Alembic in later database milestones.

## Alternatives
Document or vector databases do not directly address core transactional relationships.

## Consequences
Use schema migrations; add retrieval infrastructure only when needed.
