# Individual accounts and same-origin browser requests

Status: accepted. Sessions and Google OIDC are scheduled for Phase 1.3.

## Decision

Every MVP request derives its ownership boundary from an authenticated individual account. Phase 1.3 will store opaque session token hashes server-side and issue host-only HttpOnly cookies, with Secure over HTTPS and a SameSite setting compatible with the login callback. Protect mutations with CSRF validation. Bind login callbacks to their initiating flow and keep integration consent separate.

The web origin exposes browser API requests. In Phase 1.2, a fixed Next.js route calls the configured FastAPI origin for liveness. Before authentication, verify status, cookies, redirects, trusted proxy headers, and streaming through the selected routing mechanism.

## Alternatives

Shared workspaces would add memberships, roles and resource-sharing policies. Defer them until the product needs collaborative workflows. A cross-origin API is viable but would add CORS and credential handling. A routing layer or reverse proxy may replace individual Next.js handlers as the API grows.

## Consequences

Repository queries and tests must check ownership transitively. The browser sees a stable origin, while deployment still needs to preserve session and SSE behavior.
