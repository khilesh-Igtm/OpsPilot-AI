# Read-only Gmail workflows

Status: accepted for controlled testing. Live Gemini processing of Gmail data is blocked.

## Decision

Use Google's fixed Gmail MCP self endpoint and the three documented read tools. The Workspace OAuth client requests `gmail.readonly` through a separate incremental consent action. The existing callback verifies the Google subject and requires previously connected Calendar access in the new grant. The Gmail metadata capability remains available under the previous contract. A metadata grant alone cannot authorize the agent.

Use the existing LangGraph tool runner and validation, with a request-local allowlist, deterministic routing, and no checkpointer. The graph receives completion counts. The Gmail service alone holds excerpts and evidence until it returns a response to the owner. Provider credentials are resolved from the owner's grant immediately before calls and never enter graph context values as data. The Gmail service receives no Gemini client.

Use deterministic summaries, recommendation rules, and subject-aware reply templates. Flag partial evidence and uncertain direction. Gmail IDs identify evidence inside the OAuth token's mailbox. Account ownership comes from the authenticated server-side session.

## Alternatives

- Gmail REST provides flexible message listing and MIME access. Google's agentic Workspace transport direction and ADR 0007 favor hosted MCP. Search uses MCP thread search and projects bounded message previews. Full message or thread retrieval is an explicit action.
- Giving Gemini raw or redacted excerpts would produce more flexible prose. The current API-key deployment does not establish applicable billing, contractual, retention, and transfer safeguards. Even the paid Gemini terms describe limited safety logging. This phase has no switch for that transfer.
- Persisting Gmail conversations in the existing checkpoint store could support resumability. A short request avoids persisting source or derived Gmail content and keeps deletion obligations simpler.
- Google's dedicated CLI offers another approved transport. The hosted endpoint avoids subprocess execution, CLI credentials and additional deployment dependencies.

## Consequences

Enable Gmail explicitly after restricted-scope and MCP setup. Google can omit protected content or deny access under administrator policy. The client stops on those denials. Local excerpts, priority, follow-up and draft labels remain advisory. See [Gmail setup](../GMAIL_SETUP.md) for limits, live test instructions and release prerequisites.
