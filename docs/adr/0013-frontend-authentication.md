# Revalidate browser authentication before showing private content

Status: implemented in Phase 1.3.5.

## Decision

Keep FastAPI as the authority for cookie sessions and mutations. Use the same typed identity decoder in the Next.js server guard and browser client. The account document checks the session server-side, then the client loads profile data and the CSRF proof through a fresh same-origin request. This costs an extra passive identity read on account entry and keeps identity out of the document and RSC payloads. Both paths use no-store. Use document links to enter account and sign-in routes and resolve their server guards before streaming so unauthorized or guest-only redirects use HTTP 307.

Treat a 401 as the session ending. The existing API intentionally gives the same response for expiration, revocation and account disablement. A 403 refusal, 503 from FastAPI, transport error or malformed response receives its own recovery state. A failed logout request does not trigger an automatic retry. Only confirmed logout or authentication rejection moves the account view to sign-in.

Use a literal allowlist of protected return destinations. The only current destination is `/account`. The callback remains fixed in FastAPI, so OAuth state and session cookies require no changes. The web callback emits a local sign-in marker solely to let the verified account page notify other tabs.

Invalidate pending work and hide protected content when the document is parked, loses visibility, or receives a session notification. Refresh on focus, visibility restore and browser history restore. Use BroadcastChannel for one constant message and fall back to the regular lifecycle checks when it is unavailable. No tokens, CSRF proofs, account data or destination URLs are included in the message or stored by the application. A paused request can still commit on the server if it reached FastAPI. The next request resolves the resulting cookie and session state.

## Alternatives and limitations

Rendering the profile directly on the server would save one identity request but would put private data into the document and route payload. A persistent global auth store, periodic polling, and cookie-derived client identity would introduce additional state or traffic. The event-driven approach leaves remote revocation detection until the next revalidation or protected request. A continuously visible, idle tab may therefore keep already displayed information until it revalidates.
