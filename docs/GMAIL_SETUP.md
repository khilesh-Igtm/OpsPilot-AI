# Gmail Agent & Client Follow-ups

Gmail uses the same signed-in account page and encrypted Workspace grant as Phase 3.1. The Gmail workflow processes mail in request memory and returns bounded excerpts to the authorized browser. Its summaries are extractive, follow-ups are heuristic, and reply suggestions are editable after copying. No mailbox write operation is available. No Gmail content enters Gemini, agent checkpoints, or application logs.

## Google Cloud setup

1. Follow [Workspace setup](WORKSPACE_SETUP.md) for separate Login and Workspace OAuth clients and the exact callback configured for your frontend origin. Keep the same Workspace OAuth client and grant when enabling Gmail.
2. Enable Gmail API (`gmail.googleapis.com`) and Gmail MCP API (`gmailmcp.googleapis.com`) in the Workspace project's Google Cloud console. Mark the Workspace OAuth client **Use this client for an AI-powered agent**. Add `https://www.googleapis.com/auth/gmail.readonly` under Google Auth Platform Data Access. Keep applicable existing Metadata and Calendar scopes.
3. Use a dedicated test Google account on the consent screen's test-user list when required. Sign into OpsPilot as that same account. Google classifies Gmail read-only access as restricted. Resolve verification, assessment, privacy disclosures, administrator access and Google policy requirements before releasing to real users. [Gmail MCP setup](https://developers.google.com/workspace/gmail/api/guides/configure-mcp-server) · [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes)
4. Set `OPSPILOT_GMAIL_AGENT_ENABLED=true` in the root `.env` for Compose or the API `.env` for a host-run API. Optionally set `OPSPILOT_GMAIL_FOLLOW_UP_HOURS` between 1 and 720. The default is 72 hours. Keep workspace credentials and token encryption key in the same environment. The default for Gmail is disabled.

From the repository root in PowerShell:

```powershell
docker compose up -d --wait db
docker compose run --rm --no-deps --build api .venv/bin/alembic upgrade head
docker compose up -d --build --wait api
npm --prefix apps/web run dev -- --hostname 127.0.0.1
```

Apply migrations before running the updated API. If the API is stopped, the one-off migration command above uses the Compose network and `db` hostname without requiring an API container to be running. Revision `0006_gmail_readonly` adds a false-default permission flag and widens the transient consent capability column. Existing grants retain their encrypted tokens and capabilities on upgrade. A rollback to Phase 3.1 discards pending Gmail read-only consent attempts and marks connected read-only grants for reconnect while retaining their ciphertext. Downgrade only a disposable test database.

## Opt-in live smoke with a dedicated mailbox

1. Seed the test mailbox manually with a synthetic unread inbound message, a sent message awaiting a reply, a reply in an existing thread, and an HTML message with an attachment. Use distinct test subjects. To exercise follow-ups with new mail, set the threshold to one hour and wait past it or use existing synthetic mail older than that threshold.
2. Sign in with the test account. Connect Calendar availability first, then click **Grant Gmail read access**. Try declining one consent attempt. Reopen the authorization flow, approve it, and check that Calendar remains connected.
3. Use **Search mailbox**, **Summarize unread**, and **Find follow-ups**. Verify the actual test subject, excerpt, message timestamp, unread flag and suggested direction. Open **Read message** and **Summarize thread**. From a single-recipient latest inbound message, choose **Draft reply locally** and verify the subject and suggested text in OpsPilot. Confirm Gmail Sent and Drafts did not change and no linked resource opened.
4. Revoke the Google connection using the dedicated test account, then request another Gmail read. Check the sanitized reconnect guidance. Reconnect and confirm access. Try assigning the same test thread ID from a second unconnected OpsPilot account. It must receive a permission response. Use project-wide revocation only on a dedicated test grant. See [Workspace setup](WORKSPACE_SETUP.md).
5. Launch the stack with a blank Gemini key or demo mode. Gmail should still run through its own deterministic graph. Keep real emails and credentials out of screenshots or issue reports.

## Automated verification

The Gmail unit tests use a mocked MCP transport and synthetic identities. They cover bounded transport, parsing, cancellation, rate limits, follow-up decisions and tool order. From the repository root, run the unit tests offline and the integration tests in a distinct Compose project. The test image excludes local environment files.

```powershell
docker compose -f compose.test.yaml -p opspilot-test build integration
docker run --rm --network none opspilot-test-integration /app/.venv/bin/pytest -p no:cacheprovider
docker compose -f compose.test.yaml -p opspilot-test up --wait db-test
docker compose -f compose.test.yaml -p opspilot-test run --no-deps --build --rm integration
docker compose -f compose.test.yaml -p opspilot-test down
```

The integration suite uses disposable PostgreSQL and synthetic Google exchanges to test scope upgrades, ownership, CSRF, disconnect and Alembic. From `apps/web`, run `npm run build` then `npm run test:e2e` for production frontend tests against the fixture API. Use the dedicated mailbox smoke above to verify real Google transport and consent.

## Service boundaries and limits

| File | Responsibility |
| --- | --- |
| `app/adapters/google_workspace.py`, `app/services/workspace.py` | Incremental approval, Google subject binding, encrypted scope-aware token retrieval and refresh |
| `app/adapters/gmail.py` | Typed MCP read transport, response correlation, bounded pagination and provider errors |
| `app/adapters/gmail_content.py` | Bounded MIME, base64url and HTML-to-text extraction with attachment parts ignored |
| `app/services/gmail.py` | Trusted workflow routing, local evidence, prioritization, follow-up suggestions and draft templates |
| `app/services/tool_runner.py` | Existing graph and read-only validation. A request registry is incompatible with checkpointing |
| `app/api/gmail.py`, `apps/web/app/api/v1/gmail/workflows/route.ts` | Session, exact Origin, CSRF, limits, response validation and private cache controls |
| `apps/web/app/account/gmail-panel.tsx` | Consent guidance, plain-text evidence, partial results and local drafts |

The search uses a fixed 30-day window and accepts up to 80 characters of simple keywords. It reads up to two pages of four threads. Discovery inspects up to three candidate threads, observes up to 20 messages per thread, and declines to infer the latest message when evidence is incomplete, timestamps are unavailable, or timestamps tie. Summaries show up to eight search excerpts or five thread excerpts. Use Gmail for deeper history. The latest owned sent message can indicate a follow-up and an aged inbound message can indicate a reply, but labels and traffic direction do not establish an obligation or a client relationship. Alias, group, automated and ambiguous messages may require manual review. Gmail provider-side MCP filtering can omit data before counting it.

The API limits each process to three simultaneous workflows, eight requests per user per minute, and 30 requests total per minute. The overall workflow deadline is 12 seconds. MCP reads have a 2.5-second attempt budget and a 256 KiB response cap. A selected 5xx gets a single jittered retry. A 401 can refresh the rejected token once through the existing fenced Workspace refresh. A quota response returns a bounded Retry-After, and 403 is terminal. Partial discovery may retain independently confirmed results when a candidate was removed, malformed or too large. Deadline or authorization failures abort the request.

Only the caller's token can retrieve the specified mailbox resource. No database transaction remains open during a Gmail call. A disconnect blocks future token retrieval and revokes the Google grant. An already-issued request can still complete before the provider applies revocation.

## Data-use release gate

Google's [API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy) restricts use and onward transfer of Google user data. The [Workspace AI Tools Addendum](https://workspace.google.com/terms/ai-tools/) sets additional controls for agentic use. The [Gemini API terms](https://ai.google.dev/gemini-api/terms) permit improvement use and possible human review on unpaid services under applicable terms. Paid terms describe different processing and limited safety logging. OpsPilot has no verified deployment-specific basis for forwarding this mail to Gemini. The Gmail workflow has no provider path for email-to-LLM transfer. Treat approval, restricted-scope verification, assessment, deployment access checks and data-processing terms as prerequisites for any future production rollout.

## Troubleshooting

- Missing controls after sign-in indicate Gmail is disabled or Workspace is unconfigured. Check the API's effective non-secret settings and run the migration.
- A denied or insufficient upgrade leaves the previous grant available. Confirm the Google account matches sign-in and the consent includes both previously connected scopes and Gmail read access.
- A Google access denial calls for checking Gmail MCP enablement, the agentic client flag, the test user and administrator policy.
- An empty or partial result can reflect the search limit, policy-filtered mail, missing timestamps, or a thread exceeding the read limits. Search for a more specific subject and compare against the dedicated mailbox.
- Troubleshoot by HTTP status, sanitized error code, and the failed operation. Omit provider exceptions, bearer headers, queries, mail contents, and OAuth redirect URLs from debug reports.
