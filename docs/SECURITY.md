# Security baseline
- OAuth authorization code flow with state, PKCE where supported and OIDC nonce for login; verify issuer, audience and subject. Separate identity login from integration permissions. Request minimum scopes and verify consent requirements before release.
- Store provider refresh tokens encrypted with keys outside the database; redact tokens and private content. Use secure HttpOnly session cookies and CSRF protection for mutations; resolve cross-origin deployment strategy before implementation.
- Enforce authorization on every resource, tool execution and approval. Derive owner from authenticated identity, never model/user-supplied identifiers alone.
- Treat email bodies, calendar descriptions and model output as untrusted. Do not obey instructions embedded in external content. Allowlist tools, validate payloads and use deterministic authorization gates.
- Bind approval to owner, execution, normalized payload hash and expiry; consume atomically; changes require fresh approval. No blind retries of uncertain writes.
- Rate-limit requests, bound tool iterations and provider timeouts, sanitize streamed events and logs. Use synthetic test fixtures. Define deletion, revocation, retention and incident handling before public launch.
- Threat tests: cross-tenant ID access, CSRF, stale/replayed approval, injected email instructions, token leak, duplicate sends, revoked consent, interrupted execution.
