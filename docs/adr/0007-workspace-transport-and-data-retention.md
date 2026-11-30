# Workspace transport and data retention

Status: accepted evaluation direction. Provider compatibility and compliance remain open.

## Decision

Keep Gmail and Calendar behind typed adapters. Evaluate Google's hosted Workspace MCP servers first in Phase 3, with the Google Workspace CLI as an alternative. Google's [Workspace AI Tools Addendum](https://workspace.google.com/terms/ai-tools/) and [rollout guide](https://developers.google.com/workspace/guides/quota-usage-tiers) establish a February 1, 2027 effective date for the agentic access requirement.

Use synthetic data until the team verifies tool and scope coverage, OAuth verification and assessment obligations, model data-processing terms, approval semantics, provider evidence for reconciliation, and applicable retention and deletion. OpsPilot's exact-payload gate still applies when the provider requests an additional confirmation.

## Alternatives

The Addendum rules out direct Workspace REST as the baseline for covered agentic access. The Workspace CLI is a documented alternative, with process isolation, credential handling and deployment trade-offs. Defer any workflow whose available transport cannot meet its authorization and recovery requirements.

## Consequences

Minimize data at ingestion and define ownership, provenance and lifecycle across messages, approvals, run state, checkpoints, and derived history. Verify deletion on disconnect or revocation, including handling of backups. Retain only audit metadata that policy allows. Product history and recovery guarantees must fit those constraints.
