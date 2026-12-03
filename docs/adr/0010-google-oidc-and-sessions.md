# Google OIDC login and opaque browser sessions

Status: implemented for Phase 1.3.2. Live Google configuration and hosted CI require verification after review.

## Decision

FastAPI owns authorization initiation, callback validation, user provisioning, and sessions. Next.js forwards four fixed same-origin auth paths and asks FastAPI for identity before rendering the account page. This replaces the provisional `/api/v1` login and user routes. Google receives only `openid email profile` scopes.

Use Authlib for authorization URLs and the PKCE exchange, and joserfc for RS256 JWT verification. Discovery starts at Google's fixed discovery URL and uses explicitly trusted endpoints with HTTPS. Requests have per-operation timeouts and a total deadline. Endpoints changing in Google metadata require review of the allowlist. Each callback fetches a current JWKS, which handles key rotation and adds network latency. Tokens stay in memory during validation. OpsPilot issues its own opaque session cookie.

The database stores a ten-minute transaction with a state digest, separate browser cookie digest, nonce, PKCE verifier, and deadline. The callback commits a conditional delete before sending the code to Google. A failed exchange requires another login. Concurrency-safe subject upsert, previous-session revocation, and new-session insertion share a separate transaction.

Store only SHA-256 session token hashes. The default absolute expiry is seven days. Require exact configured Origin and a session-derived CSRF proof for authenticated mutations. Use a reusable dependency for authentication and enforce resource authorization separately. Host-only HttpOnly cookies use SameSite=Lax and Secure with a `__Host-` prefix outside explicit loopback HTTP development.

## Alternatives and consequences

A browser OAuth library would put more token handling in the frontend. Signed self-contained application JWTs would require separate revocation design. Database sessions give immediate lookup-based revocation at the cost of a database read. A signed client-side transaction cookie would still need server state to enforce single use. Storing transactions in PostgreSQL supports multiple API workers. A single flow cookie gives the most recently started login priority in one browser.

The original login implementation purged expired OAuth transactions on initiation. [ADR 0011](0011-session-lifecycle.md) moves cleanup to a bounded maintenance command and defines session retention. Production edge logging needs query and header redaction. The application disables Uvicorn access logs and filters auth route request logging in Next.js development. HttpOnly limits cookie disclosure through script, and active XSS could still act as the user through same-origin requests.
