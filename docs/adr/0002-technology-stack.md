# Technology stack

Status: accepted for Phase 1.2

## Decision
Use Next.js App Router, TypeScript, Tailwind and npm for the frontend. Use Python 3.12, FastAPI and uv for the API. Docker Compose runs the API and PostgreSQL locally. The backend uses Ruff for lint and formatting, mypy for static checking, and pytest with HTTPX2 for the framework's test client. Frontend lint uses ESLint with the Next.js, TypeScript and React Hooks rule sets.

Gemini is a future replaceable typed model adapter. Hosting and provider plans remain open.

## Alternatives
Plain React or a Node backend are viable alternatives. npm comes with Node and provides lockfile-based CI installs. uv combines resolution, lock and isolated environment management, which would otherwise require a separate locking workflow around pip. Local models remain an alternative if the later deployment and data requirements justify them.

## Consequences
Verify package compatibility, provider limits and costs before implementation.
