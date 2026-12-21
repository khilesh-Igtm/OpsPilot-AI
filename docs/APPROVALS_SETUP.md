# Phase 3.4 Workspace approvals

## Live verification

The operator confirmed all five live operations using the dedicated Workspace account and its primary test calendar through the controlled REST path.

| Operation | Live result |
| --- | --- |
| Gmail send | Passed |
| Gmail reply in the source thread | Passed |
| Calendar event creation | Passed |
| Calendar event update | Passed |
| Calendar event cancellation | Passed |

Production MCP writes remain blocked. The migration plan requires Google form elicitation where applicable, an equivalent Calendar write scope and provider-enforced version checks, and positive evidence for reconciling uncertain outcomes. OpsPilot’s dedicated-account REST path retains its February 1, 2027 UTC cutoff. [ADR 0024](adr/0024-workspace-approval-ledger.md#production-transport-migration-plan)

## Configure and start

Use a dedicated Google account and its primary test calendar. Set these values in the ignored root .env for Compose. Use the existing Workspace credentials, token key and checkpoint key. For credential-free simulation, also set OPSPILOT_DEMO_MODE=true and leave both live addresses empty. Simulated results carry the Demo label.

```dotenv
OPSPILOT_APPROVALS_ENABLED=true
OPSPILOT_APPROVALS_LIVE_EMAIL=
OPSPILOT_APPROVALS_LIVE_RECIPIENT=
```

The live gate requires OPSPILOT_AUTH_LOCAL_DEVELOPMENT=true and limits the operator and outgoing addresses to the dedicated account and recipient. Use a dedicated recipient who has agreed to receive the test. In the Workspace Google Cloud project, add https://www.googleapis.com/auth/gmail.send and https://www.googleapis.com/auth/calendar.events.owned. Keep Gmail read and Calendar availability grants. Reply and Gmail reconciliation require Gmail read access. Calendar creation and moving an event require Calendar availability. [Workspace setup](WORKSPACE_SETUP.md)

```powershell
docker compose up -d --wait db
docker compose run --rm --no-deps --build api .venv/bin/alembic upgrade head
docker compose up -d --build --wait api
npm --prefix apps/web run dev -- --hostname 127.0.0.1
```

Migration 0008_workspace_approvals adds two scope flags plus the approval and sanitized audit tables. Rollback discards approvals and marks write-enabled grants for reconnect. Use a disposable database for downgrade checks.

## Run the opt-in live smoke

From apps/web, launch the observer with the explicit dedicated-account flag. It listens for successful API decisions and prints action status. The operator signs in and confirms each card. The runner keeps no browser state or provider response artifacts.

```powershell
node scripts/approval-live-smoke.mjs --confirm-dedicated-account dedicated-account@example.test
```

1. Sign in as the configured identity, grant both write permissions, and prepare a synthetic email to the dedicated recipient. Review the card, confirm and approve. Check for a single message in Gmail Sent and the test inbox.
2. Have the test recipient send a synthetic inbound message. Stage a reply using the exact reply address and subject. Review the target message and thread then approve. Check that the reply appears in the intended Gmail thread.
3. Prepare a future standalone timed event on the test calendar. Use either zero attendees or the designated recipient. Approve and compare the event and notifications. Prepare and approve an update, then a separate cancellation. Verify each effect in Google Calendar.
4. Stage one email and one Calendar proposal together. Approving one leaves the other pending. Edit a pending card and check it requires a fresh confirmation. Reject an additional proposal and confirm zero writes. To test staleness, change a test event in Google before approving the earlier snapshot.
5. The observer completes after send, reply, create, update and cancel have each returned success, or on timeout. Inspect the Gmail and Calendar records manually as independent evidence.

## Request flow and state machine

1. A typed POST submits proposals. FastAPI checks session owner, exact Origin and CSRF. Read-only preflight snapshots resolve before the record is encrypted. The graph pauses at its interrupt and returns. Pending review occupies no worker.
2. An edit seals a new payload and a new checkpoint. The approval has a 30-minute wall-clock expiry. Each card accepts its own ID, version, digest and explicit confirmation. Reject can win before dispatch.
3. A matching decision claims checking and runs LangGraph Command resume with the sealed binding. Revalidate provider scope, Workspace grant, target snapshot and relevant availability. Commit dispatching before the single external call. The provider enforces If-Match on Calendar update and delete.
4. Record succeeded after positive acknowledgement, failed on definitive rejection, or uncertain on ambiguous I/O or a lost dispatch worker. A stale pre-dispatch claim can return to pending. Reconciliation uses reads. Separate cards prevent a successful Gmail action from implying Calendar success.

| File | Responsibility |
| --- | --- |
| app/schemas/approvals.py | Typed action variants and exact review contract |
| app/services/approval_graph.py | LangGraph interrupt and encrypted snapshot restore |
| app/services/approvals.py | Ownership, binding, revalidation, claim and sole dispatch entry |
| app/repositories/approvals.py | PostgreSQL locks, expiry, redaction and sanitized audit |
| app/adapters/approval_google.py | Fixed REST reads and writes, MIME, conditional headers and positive reconciliation |
| apps/web/app/account/approval-panel.tsx | Proposal staging, exact review and explicit decisions |

## Limits and troubleshooting

- OpsPilot disables the controlled REST fallback on February 1, 2027 UTC. External-agent production rollout requires a supported transport and live verification. Workspace data stays outside Gemini and its checkpoints. See [ADR 0024](adr/0024-workspace-approval-ledger.md).
- The production transport checklist covers the second provider confirmation, stale grant and event protection, and evidence required to reconcile uncertain writes. [MCP migration plan](adr/0024-workspace-approval-ledger.md#production-transport-migration-plan)
- Calendar writes are limited to owned primary calendar, standalone timed events and preserved existing attendees on update. Moving to a window that overlaps the original event is rejected because FreeBusy cannot distinguish it from another busy event. Availability can change between preflight and dispatch.
- Gmail sends are never retried. Use **Check provider evidence** for uncertain outcomes. Lack of Sent evidence or a missing cancelled Calendar event stays uncertain. Check the provider before starting a replacement.
- A missing consent button can indicate disabled approvals, an ineligible account, missing checkpoint key or the cutoff. A changed grant or snapshot requires a new preview. A timeout can mean the write succeeded. Refresh after the claim lease and reconcile before taking further action.
- Terminal payloads are cleared where possible, and pending or uncertain content expires after 30 minutes. Disconnect and detected revocation redact outstanding live payloads. The bounded cleanup command expires rows and removes audit history after seven days.

```powershell
docker compose exec -T api .venv/bin/python -m app.maintenance --approvals --batch-size 250
```

## Automated checks

Run the unit suite without network access and the PostgreSQL suite against the marked disposable database. The crash worker uses a synthetic provider. Playwright uses the local fixture API.

```powershell
docker compose -f compose.test.yaml -p opspilot-approvals-test build integration
docker run --rm --network none opspilot-approvals-test-integration /app/.venv/bin/pytest -p no:cacheprovider
docker compose -f compose.test.yaml -p opspilot-approvals-test up --wait db-test
docker compose -f compose.test.yaml -p opspilot-approvals-test run --no-deps --rm integration
docker compose -f compose.test.yaml -p opspilot-approvals-test down
```

## Interview questions

1. **What does the digest bind?** Canonical payload, owner, run, approval ID, grant revision, mode and review revision.
2. **Why keep mutation outside LangGraph?** Nodes may rerun on resume. PostgreSQL authorizes each dispatch claim once.
3. **How does edit invalidate approval?** It replaces the digest and interrupt checkpoint and increments the revision.
4. **What happens after a crash following provider success?** The dispatch claim becomes uncertain. Only positive provider evidence can confirm success.
5. **What does an ETag protect?** It protects the reviewed event against concurrent edits. It cannot reserve a calendar-wide gap.
