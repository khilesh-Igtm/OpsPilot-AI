# Product requirements — proposed v0.1
## Problem and audience
Freelancers, agency owners and small startup teams spend time on email triage, replies and scheduling. OpsPilot AI aims to reduce this work using natural language and voice. Demand is a hypothesis, not validated.
## MVP journeys
1. Sign in and connect Google services through consent.
2. Type a request or use browser speech recognition with editable transcript and text fallback.
3. Search and summarize authorized emails; draft a reply locally.
4. Check calendar availability; propose a meeting.
5. Preview and explicitly approve exact outbound email or calendar creation; reject or cancel instead.
6. Review conversation and execution history; disconnect integrations.
## Acceptance criteria
- No user can access another user's data or connections.
- No outbound email or calendar creation without valid approval.
- Show success only after provider confirmation; show uncertain outcomes separately.
- Handle missing permissions, ambiguous recipients, revoked grants and voice failure with actionable messages.
- Persist workflow status across process restarts; demonstrate replay/recovery in tests before release.
## Non-goals
Phone calls, Slack, WhatsApp, vector search, workflow builder, billing, enterprise SSO and autonomous background sending.
## Validation
Interview prospective users, test a narrow email triage workflow, measure task completion, approval rejection, time saved and repeat usage. Set numerical targets after baseline measurement.
