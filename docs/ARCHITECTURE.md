# Architecture — proposed v0.1
## Components
Next.js + TypeScript + Tailwind/shadcn UI; FastAPI + Python API; LangGraph orchestration; Gemini model adapter; PostgreSQL + SQLAlchemy + Alembic; Google OAuth, Gmail and Calendar adapters. Browser speech recognition is optional, with text fallback. Docker Compose for local database and API; Vercel/Railway deployment candidates. Redis/Celery deferred until durable background workload requires a queue.

```mermaid
flowchart TD
 U[User] --> W[Next.js web]
 W -->|HTTPS / SSE| A[FastAPI]
 A --> P[(PostgreSQL)]
 A --> G[LangGraph]
 G --> M[Gemini adapter]
 G --> V[Tool policy and validation]
 V --> H[Approval gate]
 H --> T[Google adapters]
 T --> E[Gmail and Calendar]
 G --> P
```
## Boundaries and lifecycle
API verifies session, resource ownership and schema. Agent proposes allowlisted tool calls. Policy validates tool arguments and permissions. Reads can execute under granted scopes; external writes require a durable approval bound to payload hash, owner and expiration. Tool results return to the agent as untrusted data. Store run state and checkpoints; stream sanitized events. Approval resumes an existing run, not a new unconstrained instruction.
## Runtime and recovery
Run states: queued, running, awaiting_approval, succeeded, failed, cancelled, uncertain. Use durable run records, bounded execution and a recoverable claim/lease strategy before production. SSE is a presentation channel, not a job queue. Reconnect using event sequence IDs; clients can query run state. No database transaction remains open during provider calls or approval waits. Reconcile external writes with unknown outcomes; exactly-once delivery is not assumed.
## Proposed repository
apps/web; apps/api/app/{api,core,models,schemas,services,repositories,agents,tools,db}; apps/api/tests; apps/api/alembic; docs; .github/workflows.
## Nonfunctional requirements
Tenant isolation, encryption of credentials, structured redacted logging, timeouts and bounded retries, reproducible migrations, explicit dependency locks. Define latency and capacity targets after measurement. Production OAuth consent, scopes, provider policies, deployment cost and browser compatibility remain to be verified.
