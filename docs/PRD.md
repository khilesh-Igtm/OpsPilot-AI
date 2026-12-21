# Product requirements — proposed v0.1
## Problem and audience
Freelancers, agency owners and small startup teams spend time on email triage, replies and scheduling. OpsPilot AI aims to reduce this work using natural language and voice. Demand remains a hypothesis. Every MVP account belongs to one person. People on the same team use independent accounts.
## MVP journeys
1. Sign in and connect Google services through consent.
2. Type a request or record a short browser microphone command with server-side transcription, an editable transcript and text fallback.
3. Search and summarize authorized emails and draft a reply in OpsPilot.
4. Check calendar availability; propose a meeting.
5. Retrieve a pending preview after reload, then approve the exact outbound email or calendar creation, reject the proposal, or cancel the run before dispatch.
6. Review history within the applicable retention limits and disconnect integrations.
## Acceptance criteria
- No user can access another user's data or connections.
- No outbound email or calendar creation without valid approval.
- Show success only after provider confirmation; show uncertain outcomes separately.
- Handle missing permissions, ambiguous recipients, revoked grants and voice failure with actionable messages.
- Persist workflow status across process restarts; demonstrate replay/recovery in tests before release.
- A cancellation that wins the race with dispatch prevents the provider call. After dispatch, the UI shows the execution status and any uncertainty.
- Disconnect or revocation blocks new provider access and initiates deletion of covered provider data.
## Non-goals
Shared team workspaces, phone calls, Slack, WhatsApp, vector search, workflow builder, billing, enterprise SSO and autonomous background sending.
## Validation
Interview prospective users, test a narrow email triage workflow, measure task completion, approval rejection, time saved and repeat usage. Set numerical targets after baseline measurement.
