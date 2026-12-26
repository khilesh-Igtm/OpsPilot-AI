# OpsPilot AI

OpsPilot AI is a voice-enabled personal operations assistant that helps users manage emails, follow-ups, meetings and schedules from one dashboard.

## Features

- Google sign-in and secure account sessions.
- Gmail search, unread email summaries, follow-up detection and reply drafts.
- Google Calendar agendas, conflict detection and meeting slot suggestions.
- Voice commands with editable transcripts, text fallback and audio responses.
- Human-in-the-loop approval for email sends and calendar changes.
- Execution history, audit logs and encrypted workflow checkpoints.

## Tech stack

- **Frontend:** Next.js, React, TypeScript, Tailwind CSS
- **Backend:** Python 3.12, FastAPI, LangGraph, Google Gemini
- **Database:** PostgreSQL, SQLAlchemy, Alembic
- **Integrations:** Google OAuth/OIDC, Gmail and Calendar APIs/MCP
- **Development:** Docker Compose, pytest, Playwright, GitHub Actions

## Getting started

### 1. Prerequisites

- Git
- Node.js 22 (22.13.1 or newer 22.x) and npm 10.9 or 11.x
- Docker Desktop running with the Linux engine and Docker Compose v2

Python and uv are only required if you want to run backend tools or tests directly on your machine.

### 2. Clone and configure

Open **Command Prompt (CMD)** on Windows. All commands below use CMD syntax.

```cmd
git clone https://github.com/khilesh-Igtm/OpsPilot-AI.git
cd OpsPilot-AI
if not exist .env copy .env.example .env
if not exist apps\web\.env.local copy apps\web\.env.example apps\web\.env.local
notepad .env
```

The example files include local database and frontend settings. Leave those defaults for a fresh local setup. If you change the database credentials, update `OPSPILOT_DATABASE_URL` to match.

**Google sign-in (required to access the dashboard):**

1. In [Google Cloud Console](https://console.cloud.google.com/), configure Google Auth Platform and create a Web application OAuth client. Add your Google account as a test user if the app is in testing mode.
2. Register the exact authorized redirect URI: `http://127.0.0.1:3000/api/auth/google/callback`.
3. Fill in these values in the root `.env`:

```dotenv
OPSPILOT_GOOGLE_CLIENT_ID=your-client-id
OPSPILOT_GOOGLE_CLIENT_SECRET=your-client-secret
```

Keep `127.0.0.1` rather than `localhost` when opening the app, so the browser origin matches the OAuth and session configuration. Never commit your real `.env` files.

### 3. Start the backend and database

From the repository root:

```cmd
docker compose up -d --wait db
docker compose run --rm --no-deps --build api .venv/bin/alembic upgrade head
docker compose up -d --wait api
```

This starts PostgreSQL, applies database migrations and starts FastAPI.

### 4. Start the frontend

Open a second CMD terminal in the repository root:

```cmd
cd apps\web
npm ci
npm run dev -- --hostname 127.0.0.1 --port 3000
```

Open [http://127.0.0.1:3000](http://127.0.0.1:3000) and sign in with Google.

| Service | URL |
| --- | --- |
| Web app | http://127.0.0.1:3000 |
| Account dashboard | http://127.0.0.1:3000/account |
| API health | http://127.0.0.1:8000/health |
| Database readiness | http://127.0.0.1:8000/ready |

### 5. Enable optional integrations

The app can start without provider keys, but the corresponding features remain disabled until configured.

| Feature | Configuration in root `.env` | Setup guide |
| --- | --- | --- |
| Gemini text generation | `OPSPILOT_GEMINI_API_KEY`, `OPSPILOT_GEMINI_MODEL` | [Gemini](docs/GEMINI_SETUP.md) |
| Persistent workflows | `OPSPILOT_CHECKPOINT_KEY` | [Phase 2 verification](docs/PHASE_2_VERIFICATION.md) |
| Google Workspace | `OPSPILOT_WORKSPACE_CLIENT_ID`, `OPSPILOT_WORKSPACE_CLIENT_SECRET`, `OPSPILOT_WORKSPACE_TOKEN_KEY` | [Workspace](docs/WORKSPACE_SETUP.md) |
| Gmail agent | `OPSPILOT_GMAIL_AGENT_ENABLED=true` | [Gmail](docs/GMAIL_SETUP.md) |
| Calendar agent | `OPSPILOT_CALENDAR_AGENT_ENABLED=true` | [Calendar](docs/CALENDAR_SETUP.md) |
| Email and calendar approvals | `OPSPILOT_APPROVALS_ENABLED=true` plus approval-specific settings | [Approvals](docs/APPROVALS_SETUP.md) |
| Voice input and output | `OPSPILOT_SPEECH_PROVIDER` plus speech-specific settings | [Voice](docs/VOICE_SETUP.md) |

Workspace uses a separate Google Cloud project and OAuth client from sign-in, with its own callback at `http://127.0.0.1:3000/api/connections/google/callback`. Follow the guides to configure scopes and connect permissions from the dashboard. Workspace and checkpoint keys must be distinct.

After editing the root `.env`, recreate the API service from the repository root:

```cmd
docker compose up -d --wait api
```

**Development status:** Local development and synthetic testing are supported. Real Workspace writes are restricted to the dedicated-account test flow; production MCP writes are blocked. The test REST fallback has a February 1, 2027 UTC cutoff. Free-tier voice is restricted to synthetic loopback testing. Review the [security and release requirements](docs/SECURITY.md) and integration guides before any customer deployment.

## Running again

From the repository root:

```cmd
docker compose up -d --wait
```

Then start the frontend from `apps\web` with `npm run dev -- --hostname 127.0.0.1 --port 3000`.

After pulling changes that include backend code or migrations, stop the API and repeat step 3 to rebuild it and upgrade the database. Run `npm ci` again if frontend dependencies changed.

To stop, press `Ctrl+C` in the frontend terminal and run `docker compose down` from the root. The PostgreSQL volume is preserved.

## Tests

Backend unit tests (requires Python 3.12 and uv 0.13.5):

```cmd
cd apps\api
uv sync --locked --python 3.12
uv run --locked pytest
uv run --locked ruff check .
uv run --locked mypy
```

Frontend checks (from the repository root):

```cmd
cd apps\web
npm ci
npm run lint
npm run typecheck
npm run build
npm exec -- playwright install chromium
npm run test:e2e
```

PostgreSQL integration tests use a separate disposable database. Run from the root:

```cmd
docker compose -f compose.test.yaml -p opspilot-db-tests up --wait db-test
docker compose -f compose.test.yaml -p opspilot-db-tests run --no-deps --build --rm integration
docker compose -f compose.test.yaml -p opspilot-db-tests down
```

## Troubleshooting

```cmd
docker compose ps
docker compose logs api
docker compose logs db
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
docker compose exec -T api .venv/bin/alembic current
```

- Docker unavailable: start Docker Desktop and check `docker version`.
- Port already in use: check `netstat -ano | findstr :3000` or `netstat -ano | findstr :8000`.
- Google login fails: verify the client credentials, test-user access and exact redirect URI.
- Missing tables or outdated API: stop the API and repeat step 3.

## Project structure

```text
apps/
  api/          FastAPI, services, LangGraph, database and tests
  web/          Next.js frontend and browser tests
docs/           Architecture, setup guides and design decisions
.github/        CI workflows
compose.yaml   Local API and PostgreSQL services
```

**More documentation:** [Architecture](docs/ARCHITECTURE.md) · [API contracts](docs/API_CONTRACTS.md) · [Database design](docs/DATABASE_DESIGN.md) · [Dashboard](docs/DASHBOARD.md) · [Authentication](docs/AUTH_RELEASE_RUNBOOK.md) · [Roadmap](docs/DEVELOPMENT_ROADMAP.md) · [Contributor instructions](AGENTS.md)
