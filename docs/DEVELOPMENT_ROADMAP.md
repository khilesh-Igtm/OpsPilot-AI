# Development roadmap
1.1 Documentation and repository review: current milestone. No runtime code required.
1.2 Bootstrap frontend and API, local PostgreSQL via Compose, environment examples, formatting, lint and CI smoke tests. Verify fresh clone instructions.
1.3 Persistence and authentication: migrations, session model, Google login and ownership tests; separate integration consent.
2. Agent core: model adapter, typed tool registry, mock tools, durable checkpoints, run events, approval lifecycle. Test failures before real integrations.
3. Gmail/Calendar integrations: narrow scopes, reads, previews, approved writes, uncertain result handling, synthetic and sandbox tests.
4. Voice UX, dashboard, execution history, usability and end-to-end tests.
5. Deployment, security review, consent verification, cost/latency measurement and customer validation.

Each milestone: requirement → design → implementation → review diff → trace requests → test success/failure → explain interview tradeoffs → commit after review. No claim of working functionality without executed evidence.
