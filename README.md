# OpsPilot AI

[Gmail Agent setup and dedicated-mailbox verification](docs/GMAIL_SETUP.md)

[Calendar Agent setup and dedicated-account verification](docs/CALENDAR_SETUP.md)

[Dashboard, execution history and audit setup](docs/DASHBOARD.md)

[Workspace approvals and dedicated-account smoke test](docs/APPROVALS_SETUP.md)

[Workspace voice commands and microphone smoke test](docs/VOICE_SETUP.md)

OpsPilot AI is a planned voice-powered operations assistant for individual accounts. See the [authentication release runbook](docs/AUTH_RELEASE_RUNBOOK.md) for Phase 1.3 configuration, verification, and maintenance.

Phase 2.1 adds an optional authenticated Gemini text endpoint. Follow the [Gemini setup guide](docs/GEMINI_SETUP.md) to enable it or run the synthetic live smoke test.

## Prerequisites

- Windows PowerShell and Git.
- Node.js 22.13.1 or a newer 22.x patch with npm 10.9 or 11.x. CI uses Node 22.
- Python 3.12 and uv 0.13.5 for host API development. Check availability with `python --version` and `uv --version`.
- Docker Desktop with the Linux engine and Docker Compose v2 or later. Run `docker version` and check for both Client and Server, then run `docker compose version`.
- Host ports 3000 for Next.js and 8000 for the API by default. PostgreSQL is reachable inside Compose on port 5432.

## Start on Windows

From the repository root, create the local Compose environment and start the API and PostgreSQL.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose config --quiet
docker compose up --build --wait --wait-timeout 90
docker compose ps
docker compose exec -T db pg_isready -h 127.0.0.1 -U opspilot -d opspilot
docker compose exec -T api .venv/bin/alembic upgrade head
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/ready
```

If you already have a Phase 1.2 root `.env`, add the database URL and relevant pool settings from `.env.example`. Match the database name, role, and password to the existing PostgreSQL volume. Avoid printing the resolved Compose environment or the connection URL.

In a second PowerShell terminal, run the web app on the host.

```powershell
Set-Location apps/web
if (-not (Test-Path .env.local)) { Copy-Item .env.example .env.local }
npm.cmd ci
npm.cmd run dev -- --hostname 127.0.0.1
```

Open the [status page](http://127.0.0.1:3000/) or call the same-origin route from a terminal.

```powershell
Invoke-RestMethod http://127.0.0.1:3000/api/health
Invoke-RestMethod http://127.0.0.1:3000/api/ready
```

The status page displays frontend availability, API liveness, and database readiness. `/health` reports whether the API process responds. `/ready` returns HTTP 200 only after a PostgreSQL query succeeds. Both checks have same-origin web routes and disable caching. Use `alembic current` and `alembic check` for schema compatibility. PostgreSQL's named volume, `postgres_data`, survives container replacement and ordinary Compose shutdown.

To stop the frontend, press Ctrl+C in its terminal. From the repository root, run `docker compose down` to stop and remove the local containers and network while keeping the database volume.

### Run the API on the host

Stop the Compose API first if it owns port 8000. The following launches the host API for liveness-only development with an empty database URL. Use Compose for database-backed development on Windows. The database hostname is available inside Compose and Psycopg's async runtime requires a selector-compatible event loop on Windows.

```powershell
Set-Location apps/api
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv sync --locked --python 3.12
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

## Environment variables

Copy the examples on initial setup. Preserve local values on subsequent runs. Git ignores the real environment files.

| Variable | Location | Purpose |
|---|---|---|
| `OPSPILOT_API_PORT` | Root `.env` | Loopback host port for the Compose API. The container listens on 8000. |
| `OPSPILOT_LOG_LEVEL` | Root `.env` for Compose or `apps/api/.env` for the host API | App lifecycle logging level. Defaults to `INFO`. |
| `POSTGRES_DB`, `POSTGRES_USER` | Root `.env` | Database and role initialized for a new local volume. Defaults to `opspilot`. |
| `POSTGRES_PASSWORD` | Root `.env` | Required local-only PostgreSQL password. The example is a development placeholder. |
| `OPSPILOT_DATABASE_URL` | Root `.env` for Compose or `apps/api/.env` for the host | `postgresql+psycopg` URL. Use `db:5432` in Compose. Percent-encode credentials. Empty disables database access and returns 503 from readiness. |
| `OPSPILOT_DB_POOL_SIZE` | API environment | Retained connections per process. Defaults to 5. |
| `OPSPILOT_DB_MAX_OVERFLOW` | API environment | Additional concurrent connections per process. Defaults to 5. |
| `OPSPILOT_DB_POOL_TIMEOUT_SECONDS` | API environment | Maximum pool checkout wait. Defaults to 10 seconds. |
| `OPSPILOT_DB_POOL_PRE_PING` | API environment | Test pooled connections before reuse. Defaults to true. |
| `OPSPILOT_DB_CONNECT_TIMEOUT_SECONDS` | API environment | Driver connection timeout. Defaults to 3 seconds. |
| `OPSPILOT_DB_READINESS_TIMEOUT_SECONDS` | API environment | Overall readiness probe deadline, including checkout and query. Defaults to 2 seconds. |
| `OPSPILOT_API_URL` | `apps/web/.env.local` | Server-side FastAPI origin for both proxies. Defaults to `http://127.0.0.1:8000`. Change it if the API uses a different host port. |
| `OPSPILOT_GOOGLE_CLIENT_ID`, `OPSPILOT_GOOGLE_CLIENT_SECRET` | Root `.env` | Web OAuth credentials for FastAPI. Blank credentials disable login. |
| `OPSPILOT_GOOGLE_REDIRECT_URI` | Root `.env` | Exact Google-authorized callback URI on the frontend origin. |
| `OPSPILOT_FRONTEND_URL` | Root `.env` | Bare browser origin used for redirects and Origin validation. |
| `OPSPILOT_SESSION_TTL_SECONDS` | Root `.env` | Absolute session lifetime. Defaults to 604800 seconds, or seven days. |
| `OPSPILOT_SESSION_IDLE_TIMEOUT_SECONDS` | Root `.env` | Idle deadline after the last recorded activity. Defaults to 86400 seconds. |
| `OPSPILOT_SESSION_ACTIVITY_INTERVAL_SECONDS` | Root `.env` | Minimum interval between persisted activity writes. Defaults to 300 seconds. |
| `OPSPILOT_SESSION_RETENTION_SECONDS` | Root `.env` | Retain expired or revoked sessions for this many seconds. Defaults to 2592000. |
| `OPSPILOT_SESSION_COOKIE_SECURE`, `OPSPILOT_AUTH_LOCAL_DEVELOPMENT` | Root `.env` | Secure defaults to true. Local loopback HTTP requires secure=false and local development=true. |

The API accepts `sslmode` and `sslrootcert` as optional URL query parameters. The example database role is a local development role. A production setup should give the runtime and migration roles the permissions they each need.

The activity interval must be shorter than the idle timeout, and the idle timeout must fit within the absolute lifetime. If you previously configured a shorter TTL, set the idle and activity values together. Requests at either expiration boundary fail authentication.

## Configure Google sign-in locally

1. In Google Cloud Console, select your project and open Google Auth Platform. Configure the branding, audience, and consent screen. For an external app in testing mode, add your account as a test user.
2. Create an OAuth client of type **Web application**. Add the authorized redirect URI `http://127.0.0.1:3000/api/auth/google/callback` exactly. The backend uses OpenID Connect rather than a browser SDK. The requested scopes are `openid email profile`.
3. Copy the auth settings from `.env.example` into the root `.env` if missing. Set the real client ID and secret there. Match the exact frontend origin and use `127.0.0.1` consistently when opening the app.
4. Start the services from the repository root and apply the current revision.

```powershell
docker compose config --quiet
docker compose up --build --wait --wait-timeout 90
docker compose exec -T api .venv/bin/alembic upgrade head
docker compose exec -T api .venv/bin/alembic current
```

From `apps/web`, run `npm.cmd ci` and `npm.cmd run dev -- --hostname 127.0.0.1`. Open the status page, select **Sign in**, then select **Continue with Google**. Confirm that the account page displays the signed-in identity. Reload it, open it in a second tab in the same browser profile, and sign out in the first tab. Both tabs should return to sign-in when they revalidate. Use Back and Forward and confirm that the signed-out browser cannot show the former profile. Cancel consent on a fresh login to exercise the fixed sign-in error page.

### Upgrade an existing Phase 1.3.2 database

Drain or stop old API workers before applying the required activity column. The migration preserves the existing PostgreSQL volume and backfills from session creation time. Older sessions may require fresh sign-in.

```powershell
docker compose up --wait db
docker compose stop api
docker compose build api
docker compose run --rm --no-deps api .venv/bin/alembic upgrade head
docker compose up --wait api
docker compose exec -T api .venv/bin/alembic current
docker compose exec -T api .venv/bin/alembic check
```

### Verify session management in a browser

Sign into one account in two separate browser profiles. Open **Active sessions** and verify that each profile marks its own session. From one profile, revoke the other session and check that the other profile returns to sign-in on reload. Sign into the second profile again, then select **Sign out of all devices** and verify that both profiles lose access. A page left open without interaction records no activity. A subsequent protected action or request detects expiration or revocation.

### Run authentication maintenance

Run from the repository root, using the same database and session policy as the API.

```powershell
docker compose exec -T api .venv/bin/python -m app.maintenance --batch-size 250
```

This deletes at most the requested batch size **per table**. Sessions qualify after their absolute expiry, idle expiry, or revocation passes the retention period. OAuth transactions qualify at the ten-minute expiry boundary. A production scheduler can invoke the same module from the release image with the API database settings. Run it periodically and monitor the JSON deletion counts. If a batch reaches the limit, another run can drain the backlog. The CLI has a 30-second database deadline and can be retried safely.

For a redirect mismatch, compare the registered URI, configured URI, and browser host exactly. For an invalid or expired flow, start a new login in the same browser. For an unavailable error, check the API's readiness and migration revision, then check whether the API can reach Google's discovery, token and JWKS endpoints. Avoid dumping callback URLs, request headers, credentials, or tokens while debugging. [Google OIDC setup](https://developers.google.com/identity/openid-connect/openid-connect)

## Database and migration workflow

The FastAPI lifespan creates a lazy SQLAlchemy engine per process and disposes it on shutdown. The engine manages connection reuse, including checkout pre-ping. A database session belongs to one request, unit of work, or concurrent task. `UserRepository` flushes writes so generated values and constraint errors are visible to the caller. The caller controls commit and rollback, normally through `async with session.begin():`. Leaving a plain session context closes it and rolls back pending changes. End transactions before external-provider calls.

Run inspection and migrations explicitly from the repository root. The CLI runs inside the Compose network where it can resolve `db`.

```powershell
docker compose exec -T api .venv/bin/alembic history
docker compose exec -T api .venv/bin/alembic upgrade head --sql
docker compose exec -T api .venv/bin/alembic upgrade head
docker compose exec -T api .venv/bin/alembic current
docker compose exec -T api .venv/bin/alembic check
docker compose exec -T db psql -U opspilot -d opspilot -c '\d+ users'
```

To generate a future revision, first update the ORM model, rebuild the API image, and bring the development schema up to the current head. Mount the migration directory so the generated file is saved to the working tree.

```powershell
docker compose up --build --wait api
docker compose exec -T api .venv/bin/alembic upgrade head
$migrationDir = (Resolve-Path apps/api/migrations).Path
docker compose run --rm --no-deps --volume "${migrationDir}:/app/migrations" api .venv/bin/alembic revision --autogenerate -m "describe the schema change"
```

Review the generated revision in `apps/api/migrations/versions`. Rebuild before applying it from the API image, then verify `current` and `check`. Run downgrade exercises only on the disposable test service. The normal development database can contain data.

## Checks

Run the API commands from `apps/api`.

```powershell
uv sync --locked --python 3.12
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv run --locked pytest
```

The default test invocation runs the unit suite. From the repository root, run PostgreSQL integration tests in their own Compose project.

```powershell
docker compose -f compose.test.yaml -p opspilot-db-tests up --wait --wait-timeout 90 db-test
docker compose -f compose.test.yaml -p opspilot-db-tests run --no-deps --build --rm integration
docker compose -f compose.test.yaml -p opspilot-db-tests down
```

The test database runs in tmpfs with a dedicated database and role, no published port, and an initialization marker. The suite checks those values before destructive migration or data cleanup. PostgreSQL-specific checks include concurrent duplicate subjects, transaction rollback, and upgrade → downgrade → re-upgrade with schema drift detection.

Run the frontend commands from `apps/web`.

```powershell
npm.cmd ci
npm.cmd run lint
npm.cmd run typecheck
npm.cmd run build
npm.cmd exec -- playwright install chromium
npm.cmd run test:e2e
npm.cmd run start -- --hostname 127.0.0.1
```

From the root, `docker compose --env-file .env.example config --quiet` validates the sample configuration without starting containers. GitHub Actions runs the locked checks and isolated database suite. Backend auth tests use synthetic Google signing keys and mocked HTTP endpoints. Playwright uses Chromium and a local fixture behind the real Next.js proxy. The web job also verifies both probes before and during a database outage and after PostgreSQL restarts.

## Troubleshooting

| Symptom | Check |
|---|---|
| Docker client shows an engine or pipe error | Check `docker context show` and `docker version`. Confirm Docker Desktop is running with its Linux engine and that your shell can access it. |
| Port 8000 or 3000 is unavailable | Inspect `Get-NetTCPConnection -State Listen -LocalPort 3000,8000`. For an API port change, update both `OPSPILOT_API_PORT` and `OPSPILOT_API_URL`. Pass `--port` to Next.js to change its port. |
| Status page shows **Unavailable** | Request the direct API URL, then the web origin's `/api/health`. Check `docker compose logs api` and restart Next.js if you changed `.env.local`. The proxy stops waiting for the API after three seconds. |
| PostgreSQL is unhealthy | Run `docker compose ps` and `docker compose logs db`. Initialization variables apply to an empty volume. Changing the environment does not change credentials in an existing volume. |
| `/health` works and `/ready` returns 503 | Check that the API has a database URL pointing to `db:5432` and that its database and role match PostgreSQL. Check `pg_isready` inside the database container. The API uses bounded probes and can recover on a subsequent request. |
| `/ready` works but the users table is missing | Run `alembic current`, then apply the migration explicitly with `alembic upgrade head`. |
| Account check temporarily unavailable | Check the same-origin `/api/health` and `/api/ready` endpoints. Use **Try again** after recovery. Inspect status and cache headers without copying session cookies or the `/me` response body. |
| npm is blocked by PowerShell script policy | Use `npm.cmd` as shown above. |
| A lockfile check fails | Check the declared runtimes and tool versions. If a manifest change was intentional, regenerate its lockfile and review the diff together. |

## Repository layout

- `apps/api/app/api` contains HTTP routes. `apps/api/app/core` contains settings and logging. `app/db` manages the engine and session dependency, `app/models` holds the users mapping, and `app/repositories` contains typed database operations.
- `apps/api/app/adapters/google_oidc.py` handles discovery, code exchange, and signature and claim validation. `app/services/auth.py` owns OAuth and session transactions. `app/api/auth.py` handles cookies, redirects, origin checks, and authenticated dependencies.
- `apps/api/migrations` contains the Alembic environment and revisions. `apps/api/tests` contains unit and PostgreSQL integration tests.
- `apps/web/app` contains the status and protected account pages, styles, health routes, and the fixed auth proxy. `apps/web/e2e` contains synthetic browser scenarios.
- `compose.yaml` defines development services, `compose.test.yaml` defines disposable database tests, and `.github/workflows/ci.yml` defines verification jobs.
- `docs` contains the design documents and ADRs.

Start with the [PRD](docs/PRD.md), [architecture](docs/ARCHITECTURE.md), [security](docs/SECURITY.md), [API contracts](docs/API_CONTRACTS.md), [database design](docs/DATABASE_DESIGN.md), and [roadmap](docs/DEVELOPMENT_ROADMAP.md). Contributors follow [AGENTS.md](AGENTS.md).
