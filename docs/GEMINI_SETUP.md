# Gemini text generation

Phase 2.1 exposes a backend-only text generation endpoint. It uses the async [Google Gen AI SDK](https://googleapis.github.io/python-genai/) and the Gemini Developer API. The example model, [Gemini 3.1 Flash-Lite](https://aistudio.google.com/docs/models/gemini-3.1-flash-lite), is a stable text-capable model with free-tier pricing where available. Check the project's quota and current [pricing and data-use terms](https://aistudio.google.com/docs/pricing#gemini-3.1-flash-lite) before enabling access. Use synthetic, non-sensitive prompts for development and smoke tests.

## Configure and run

Create a Gemini Developer API key in [Google AI Studio](https://aistudio.google.com/apikey). Add the key to the ignored root `.env` for Compose or to the ignored API `.env` for host development. Set `OPSPILOT_GEMINI_MODEL=gemini-3.1-flash-lite` alongside it, or select another Gemini model supporting text generation on the Developer API `v1` endpoint. Recreate the API container after changing environment values. A blank key leaves generation disabled.

| Setting | Example or default | Effect |
|---|---|---|
| `OPSPILOT_LLM_PROVIDER` | `gemini` | Selects the provider at startup. Unsupported values fail configuration validation |
| `OPSPILOT_GEMINI_API_KEY` | blank | Server-side API key |
| `OPSPILOT_GEMINI_MODEL` | `gemini-3.1-flash-lite` in example files | Required when a key is set |
| `OPSPILOT_GEMINI_TIMEOUT_SECONDS` | 20 | Wall-clock provider deadline including attempts and backoff. Configurable from 0.1 to 60 seconds |
| `OPSPILOT_GEMINI_MAX_OUTPUT_TOKENS` | 512 | Provider output token budget. Configurable from 1 to 2,048 |
| `OPSPILOT_GEMINI_MAX_ATTEMPTS` | 3 | Total provider attempts, including the first. Configurable from 1 to 4 |
| `OPSPILOT_GEMINI_RETRY_BASE_SECONDS` | 0.25 | First full-jitter delay ceiling |
| `OPSPILOT_GEMINI_RETRY_MAX_SECONDS` | 2 | Backoff delay ceiling |
| `OPSPILOT_GEMINI_CONCURRENCY` | 4 | Maximum simultaneous generations per API process |
| `OPSPILOT_GEMINI_USER_REQUESTS_PER_MINUTE` | 4 | Rolling per-account admission limit per process |
| `OPSPILOT_GEMINI_REQUESTS_PER_MINUTE` | 12 | Rolling total admission limit per process |

The authenticated endpoint also requires the Phase 1 database and login configuration. The smoke command tests the same adapter and service directly, so it does not require an authenticated browser or database. Start Compose from the root:

```powershell
docker compose up --build --wait api
docker compose exec -T api .venv/bin/python -m app.gemini_smoke --live
```

For a host smoke test, run from the API directory:

```powershell
uv sync --locked --python 3.12
uv run --locked python -m app.gemini_smoke --live
```

The explicit flag permits real inference against a synthetic prompt. The command prints a success message or a fixed error code. Automated tests substitute SDK HTTP transport and require no Gemini key.

## Verify native tool calling

With the same key and a Gemini model that supports native function calling, run the tool smoke command from the API directory. It enters the same LangGraph runner as the API, asks the model to add synthetic numbers, requires a completed calculator execution and verifies that final text contains the correct result.

```powershell
uv run --locked python -m app.tool_smoke --live
```

For Compose, use `docker compose exec -T api .venv/bin/python -m app.tool_smoke --live`. The command prints a fixed diagnostic on failure. If Gemini answers directly, the API may return a valid text-only result and the smoke command still fails because it did not verify tool execution.

For a dependent workflow, run the following from the API directory.

```powershell
uv run --locked python -m app.workflow_smoke --live
```

For Compose, use `docker compose exec -T api .venv/bin/python -m app.workflow_smoke --live`. The smoke verifies an actual clock call, the executed addition of 23 and 19, the use of its result as an operand in a later executed multiplication by 3, and the final answer `126`. A direct answer, two calculator calls in the same batch, or the right final text with unrelated tool output fails the smoke. A model may need to be configured with a larger per-attempt output cap if the diagnostic is `tool_budget_exhausted`. All three commands require `--live` for provider access.

The tool route allows three execution rounds, six calls, and an 8,192-token output allowance across all provider attempts. Each attempt also uses the configured Gemini output cap and shares the existing overall timeout. Tools have two-second execution deadlines and 2 KiB JSON limits per argument object or result. A `tool_invalid_call` points to malformed or duplicate calls. A `tool_denied` points to a name outside the read-only allowlist. A `tool_budget_exhausted` means the run hit an execution, output or graph step limit. Check the configured per-attempt output cap and retry count if synthetic requests repeatedly exhaust the budget. Use the fixed error code for diagnostics and keep graph state out of logs.

## Persistent runs and offline demo

Apply the Alembic migration before enabling persistent runs. Set `OPSPILOT_CHECKPOINT_KEY` to a randomly generated 32-byte key encoded as 64 hex digits. Keep the same key across workers and restarts, outside source control. A blank key disables persistent runs. `OPSPILOT_RUN_RETENTION_SECONDS` defaults to one hour. The execution window starts at the first resume and uses the existing Gemini timeout setting, including restart downtime.

```powershell
docker compose exec -T api .venv/bin/alembic upgrade head
docker compose exec -T api .venv/bin/python -m app.maintenance --runs --batch-size 250
```

Schedule the bounded cleanup command regularly. Each run keeps up to 512 KiB of encrypted content. Account deletion cascades to runs. Coordinate retention with database backups. Key replacement makes earlier checkpoints unreadable. Delete their rows or let them expire before rotating the key.

For offline inference, explicitly set `OPSPILOT_DEMO_MODE=true` and restart the API. Use `demo hello` on either generation route or `demo calculate`, `demo time`, and `demo workflow` on the tool route. The UTC clock uses a fixed synthetic instant. HTTP requests still use normal session authentication. From the API directory, run `uv run --locked python -m app.demo_smoke` to exercise the same provider, graph and tools without credentials, a database, or an HTTP session.

Run the isolated PostgreSQL restart smoke from the repository root. It leaves the original worker's claim unreleased after a durable boundary and constructs a fresh engine and service to recover the run.

```powershell
docker compose -f compose.test.yaml -p opspilot-recovery-test up --wait db-test
docker compose -f compose.test.yaml -p opspilot-recovery-test run --no-deps --build --rm integration /app/.venv/bin/pytest -m postgres tests/integration/test_runs.py -k restart_recovery
docker compose -f compose.test.yaml -p opspilot-recovery-test down
```

A `run_busy` conflict can be checked again through the status route. A terminal `uncertain` run requires a fresh request. A `run_incompatible` conflict indicates a different mode or checkpoint state version.

## Debugging

### Evaluation

From the API directory, run the scripted suite or the local concurrency benchmark. Omit `--json` for a terminal summary.

```powershell
uv run --locked python -m app.evaluation --json
uv run --locked python -m app.evaluation --benchmark --json
```

For an explicit live sample, configure Gemini credentials and model and disable demo mode before running the following command. It sends six fixed synthetic prompts sequentially, uses one provider attempt per inference, and reserves at most 512 output tokens per inference and 2,048 per tool run. A case has a 15-second deadline. Output includes case IDs, sanitized outcome codes, latency, provider attempts, executed tool count and reported versus unknown token usage.

```powershell
uv run --locked python -m app.evaluation --live --json
```

Use the existing disposable PostgreSQL integration project to run `tests/integration/test_phase2_review.py -k subprocess_kill` for the process-level recovery smoke. It waits for a known safe boundary or in-flight marker, kills the worker, advances the test lease, and runs a fresh worker against the same database.

- `gemini_disabled`. Check that the API process received both Gemini settings. Restart it after editing environment values.
- `gemini_credentials` or `gemini_model_unavailable`. Verify the key's project, API restrictions, model spelling, version compatibility, and project or regional access in AI Studio.
- `gemini_quota` and `generation_rate_limit` are different. Check project quota for the former. Honor the endpoint's `Retry-After` on local throttling. Limits are process-local and reset on restart. Account for every worker and retry when estimating project consumption.
- `gemini_timeout`, `generation_busy`, or `gemini_unavailable`. Check provider status, total deadline, and concurrent demand. A canceled call may still consume provider quota.
- `gemini_blocked`, `gemini_empty`, or `gemini_malformed`. Verify the request using synthetic text. Block and malformed errors intentionally omit the provider payload. The service returns plain text and metadata. Treat its output as untrusted data.

Keep credentials, session headers, prompts, and generated content out of logs and diagnostics. Use the [API contract](API_CONTRACTS.md#text-generation) and [ADR](adr/0014-gemini-text-generation.md) for access and retry behavior.
