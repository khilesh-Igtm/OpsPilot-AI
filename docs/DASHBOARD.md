# Phase 3.6 dashboard

Open `/account` after sign-in. Dashboard links jump to the assistant, Gmail, Calendar, approval inbox, history, audit log and settings. The assistant uses the existing reviewed voice transcript and text command field. Workspace connection cards report the current permission state. Use **Refresh** to reload the overview after a workflow or approval decision.

## Update an existing local stack

Build the new API image, start the existing database if needed, and apply the migration with a one-off API container before replacing the running API. Reusing the database service preserves its volume and existing OAuth grants.

```powershell
docker compose build api
docker compose up -d --wait db
docker compose run --no-deps --rm api .venv/bin/alembic upgrade head
docker compose up -d --no-deps --wait api
docker compose exec -T api .venv/bin/alembic current
```

Expect `0009_workspace_activity (head)` for Phase 3.6. Schedule `docker compose exec -T api .venv/bin/python -m app.maintenance --approvals` periodically in deployed environments. Each invocation removes one bounded batch of expired Workspace history along with its existing approval work. User deletion cascades to owned metadata.

The browser reads a same-origin dashboard endpoint. FastAPI derives the owner from the authenticated cookie and applies the owner predicate in SQL before pagination. The overview counts retained records, including individual approval actions. Recent activity and history include mode, workflow, status and timestamps. Workspace durations are measured wall time. Agent and approval durations show elapsed record time for terminal outcomes and can include waiting time. The audit log contains approval decisions, terminal agent run states and Workspace outcomes. Execution detail displays tool names and statuses plus bounded associated events. Older Workspace reads predate metadata collection.

Use source, status and workflow filters to narrow history. If the database or checkpoint is temporarily unavailable, retry the affected view. A deleted or expired item can disappear after a page loads. Refresh to reflect current retention and state. Workspace commands can still return a result if history recording fails. The API logs a generic history warning for operators.

## Local verification and troubleshooting

The signed-in local browser loaded account metrics in Overview, execution rows in Execution History, and approval events in Audit Log at `http://127.0.0.1:3001/account`. All three anonymous requests returned `401` through both the direct API and the same-origin proxy after recovery. The API and PostgreSQL were healthy, and the post-restart API log check found no dashboard error markers.

The original outage came from a stale API image. Both `alembic current` and `alembic heads` reported `0008_workspace_approvals`, and direct requests to `/api/v1/dashboard`, `/api/v1/dashboard/executions`, and `/api/v1/dashboard/audit` returned `404` despite healthy liveness and readiness. Rebuilding the image made the routes and revision `0009` available. Applying `0009` and recreating the API restored all three views. A separate Next.js production process on port `3000` returned `500` with no usable `.next` build on disk. Rebuilding and restarting that process restored its proxy. Check the port in the browser before diagnosing the frontend.

## Production release requirements

Free Tier voice stays limited to synthetic loopback development. Hosted production speech requires approved billing, a dedicated speech key, customer disclosure, and review of retention and regional requirements. Production MCP writes remain blocked pending the supported transport and verification. Visual exact-payload approval gates and the dedicated-account REST cutoff still apply. The open transitive `orjson` advisories remain tracked separately. [Voice setup](VOICE_SETUP.md) · [Approval transport](adr/0024-workspace-approval-ledger.md#production-transport-migration-plan) · [Open dependency advisories](SECURITY.md#open-orjson-advisories) · [Dashboard decision](adr/0026-dashboard-history.md)

## Interview questions

1. **How does history enforce ownership?** Every source selects rows using the session-derived owner before aggregation or pagination.
2. **Why add a table?** Gmail and Calendar read attempts were ephemeral. The new table retains only the metadata needed to build history.
3. **What is allowed in tool details?** The projection includes allowlisted tool names and operation statuses. Arguments and returned evidence stay outside it.
4. **Why can a Workspace command succeed while history is unavailable?** The provider result and the best-effort history transaction have independent failure boundaries.
5. **How does the inbox preserve approval guarantees?** It submits decisions through the existing exact-payload API, which validates version, ownership, expiry and the dispatch fence.
