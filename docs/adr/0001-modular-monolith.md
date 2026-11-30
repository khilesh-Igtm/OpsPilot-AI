# Modular monolith

Status: accepted

## Decision
One monorepo with one FastAPI backend deployable and explicit module boundaries. The Next.js frontend has its own runtime.

## Alternatives
Microservices add deployment and network complexity at current scale.

## Consequences
Extract independently scaling modules later; enforce boundaries now.
