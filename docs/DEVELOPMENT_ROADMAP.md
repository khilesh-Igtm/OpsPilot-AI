# Development roadmap
1.1 Documentation and repository review. No runtime code required.
1.2 Bootstrap frontend and API, local PostgreSQL via Compose, environment examples, formatting, lint and CI smoke tests. Verify fresh clone instructions.
1.3.1 Database foundation: async PostgreSQL access, the users table, explicit Alembic migrations, and connectivity readiness.
1.3.2 Google OIDC login, opaque server-side sessions, and a protected account page. Keep integration consent separate.
1.3.3 Idle expiry, session visibility and revocation, and bounded authentication cleanup.
1.3.4 Backend authorization dependencies, owner-scoped repository access, and PostgreSQL isolation tests.
1.3.5 Public, guest-only and protected web routes, typed auth UX, and browser session revalidation.
1.3.6 Authentication release verification, audit fixes, and the [operational runbook](AUTH_RELEASE_RUNBOOK.md).
2. Agent core: model adapter, typed tool registry, mock tools, durable checkpoints, run events, approval lifecycle. Test failures before real integrations.
2.1 Gemini text generation: async adapter, configurable model, authenticated API, and bounded execution.
2.2 Typed LLM provider contract with Gemini lifecycle injection and shared execution policy.
2.3 Native tool proposals, a bounded read-only registry and execution loop, and synthetic smoke verification.
3. Gmail/Calendar integrations: evaluate hosted Google Workspace MCP first, confirm transport and data handling, then implement narrow scopes, reads, previews, approved writes, and uncertain result handling. Use synthetic tests until provider requirements are verified.
4. Voice UX, dashboard, execution history, usability and end-to-end tests.
5. Deployment, security review, consent verification, cost/latency measurement and customer validation.

Each milestone: requirement → design → implementation → review diff → trace requests → test success/failure → explain interview tradeoffs → commit after review. No claim of working functionality without executed evidence.
