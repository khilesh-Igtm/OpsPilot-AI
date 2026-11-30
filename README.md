# OpsPilot AI

OpsPilot AI is a planned voice-powered operations assistant for individual accounts. Phase 1.2 provides a system status page, a FastAPI liveness endpoint, and a local PostgreSQL service.

## Prerequisites

- Windows PowerShell and Git.
- Node.js 22.13.1 or a newer 22.x patch with npm 10.9 or 11.x. CI uses Node 22.
- Python 3.12 and uv 0.13.5 for host API development. Check availability with `python --version` and `uv --version`.
- Docker Desktop with the Linux engine and Docker Compose v2 or later. Run `docker version` and check for both Client and Server, then run `docker compose version`.
- Host ports 3000 for Next.js and 8000 for the API by default. PostgreSQL is reachable inside Compose on port 5432.

## Start on Windows

From the repository root, create the local Compose environment and start the API and PostgreSQL.

```powershell
Copy-Item .env.example .env
docker compose config --quiet
docker compose up --build --wait --wait-timeout 90
docker compose ps
docker compose exec -T db pg_isready -h 127.0.0.1 -U opspilot -d opspilot
Invoke-RestMethod http://127.0.0.1:8000/health
```

In a second PowerShell terminal, run the web app on the host.

```powershell
Set-Location apps/web
Copy-Item .env.example .env.local
npm.cmd ci
npm.cmd run dev -- --hostname 127.0.0.1
```

Open the [status page](http://127.0.0.1:3000/) or call the same-origin route from a terminal.

```powershell
Invoke-RestMethod http://127.0.0.1:3000/api/health
```

Both HTTP endpoints return `{"status":"ok"}` on success. The page checks the API on load and offers **Check again**. The web route reports an unavailable upstream as HTTP 503. PostgreSQL readiness is checked independently with `pg_isready`. Its named volume, `postgres_data`, survives container replacement and ordinary Compose shutdown.

To stop the frontend, press Ctrl+C in its terminal. From the repository root, run `docker compose down` to stop and remove the local containers and network while keeping the database volume.

### Run the API on the host

Stop the Compose API first if it owns port 8000. From the repository root, run the following. The API can start without PostgreSQL, Google, or Gemini credentials.

```powershell
Set-Location apps/api
Copy-Item .env.example .env
uv sync --locked --python 3.12
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

## Environment variables

Copy the examples on initial setup. Preserve local values on subsequent runs. Git ignores the real environment files.

| Variable | Location | Purpose |
|---|---|---|
| `OPSPILOT_API_PORT` | Root `.env` | Loopback host port for the Compose API. The container listens on 8000. |
| `OPSPILOT_LOG_LEVEL` | Root `.env` for Compose or `apps/api/.env` for the host API | App lifecycle logging level. Defaults to `INFO`. |
| `POSTGRES_DB`, `POSTGRES_USER` | Root `.env` | Database and role initialized for a new local volume. Defaults to `opspilot`. |
| `POSTGRES_PASSWORD` | Root `.env` | Required local-only PostgreSQL password. The example is a development placeholder. |
| `OPSPILOT_API_URL` | `apps/web/.env.local` | Server-side FastAPI origin. Defaults to `http://127.0.0.1:8000`. Change it if the API uses a different host port. |

## Checks

Run the API commands from `apps/api`.

```powershell
uv sync --locked --python 3.12
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv run --locked pytest
```

Run the frontend commands from `apps/web`.

```powershell
npm.cmd ci
npm.cmd run lint
npm.cmd run typecheck
npm.cmd run build
npm.cmd run start -- --hostname 127.0.0.1
```

From the root, `docker compose --env-file .env.example config --quiet` validates the sample configuration without starting containers. GitHub Actions installs from the lockfiles, runs the checks, and uses the web build for a Compose smoke test covering PostgreSQL readiness, direct API liveness, and same-origin success and failure responses.

## Troubleshooting

| Symptom | Check |
|---|---|
| Docker client shows an engine or pipe error | Check `docker context show` and `docker version`. Confirm Docker Desktop is running with its Linux engine and that your shell can access it. |
| Port 8000 or 3000 is unavailable | Inspect `Get-NetTCPConnection -State Listen -LocalPort 3000,8000`. For an API port change, update both `OPSPILOT_API_PORT` and `OPSPILOT_API_URL`. Pass `--port` to Next.js to change its port. |
| Status page shows **Unavailable** | Request the direct API URL, then the web origin's `/api/health`. Check `docker compose logs api` and restart Next.js if you changed `.env.local`. The proxy stops waiting for the API after three seconds. |
| PostgreSQL is unhealthy | Run `docker compose ps` and `docker compose logs db`. Initialization variables apply to an empty volume. Changing the environment does not change credentials in an existing volume. |
| npm is blocked by PowerShell script policy | Use `npm.cmd` as shown above. |
| A lockfile check fails | Check the declared runtimes and tool versions. If a manifest change was intentional, regenerate its lockfile and review the diff together. |

## Repository layout

- `apps/api/app/api` contains HTTP routes. `apps/api/app/core` contains settings and logging. `apps/api/tests` covers liveness and settings validation.
- `apps/web/app` contains the status page, its client component, styles, and the server-side health route.
- `compose.yaml` defines API and PostgreSQL services. `.github/workflows/ci.yml` defines verification jobs.
- `docs` contains the design documents and ADRs.

Start with the [PRD](docs/PRD.md), [architecture](docs/ARCHITECTURE.md), [security](docs/SECURITY.md), [API contracts](docs/API_CONTRACTS.md), [database design](docs/DATABASE_DESIGN.md), and [roadmap](docs/DEVELOPMENT_ROADMAP.md). Contributors follow [AGENTS.md](AGENTS.md).
