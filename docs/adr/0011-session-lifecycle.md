# Session inactivity, revocation, and retention

Status: implemented in Phase 1.3.3.

## Decision

Keep the opaque PostgreSQL session and the existing Google OIDC boundaries. A session is usable only when its owner is active, it has no revocation timestamp, and both its absolute expiry and its last activity plus idle timeout are strictly later than the current UTC time. Defaults are seven days absolute, 24 hours idle, five minutes between persisted activity updates, and 30 days of retention after revocation or expiration. The activity interval must be below idle timeout, which must be at or below absolute TTL.

Identity and session list reads leave activity alone. The account page sends an Origin- and CSRF-checked activity request on genuine visible pointer or keyboard input, sampled at the smaller of 60 seconds and the configured write interval. Backend validation and throttling apply independently. The stored timestamp can lag interaction. After acquiring the session row lock, the activity handler reads the clock again and conditionally updates a still-live row. It updates only the activity timestamp.

Session lists and individual revocation use owner-scoped queries. Logout-all locks the user row and revalidates the caller. Login's user upsert holds the same row until session issuance commits. If logout-all obtains the lock first, a later login may create a valid session. If login commits first, logout-all covers the new session when the calling session remains valid. If login rotated the calling token first, logout-all using that token returns 401. Revocation applies across API instances on subsequent authentication checks. A request that was already authorized can finish.

Backfill existing last activity with creation time. This preserves rows and the absolute deadline, and may require older sessions to sign in again at rollout. The migration stores no device, IP, or browser fingerprint.

Use an explicit maintenance command with the API's session policy and database configuration. Per invocation, delete one limited batch each of expired OAuth transactions and sessions past retention. PostgreSQL row locks skip in-progress entries. Expired OAuth transactions are ineligible for login even when cleanup is delayed. Log completed session actions and deletion counts without identifiers or credentials.

## Alternatives

Touching sessions on all reads would let prefetch, polling, and passive browser traffic extend idle life. Updating on every interaction would add write and index churn. Database row locks and conditional writes cover multiple backend instances without a second store. Stateless JWTs would need a separate revocation strategy. Process timers or a permanent worker would add deployment complexity to maintenance.

## Deployment considerations

Drain old API workers and apply the migration once before serving this release. Old workers insert sessions without the required activity column. Keep clocks synchronized and use matching policy settings across API instances and maintenance invocations. Coordinate idle policy increases with session revocation if previously idle sessions should stay invalid. Use a scheduler to run the command and monitor its bounded counts. HTTPS, Secure host-only cookies, and ingress log redaction still apply. Active same-origin script can send actions as the current user, and revocation checks cannot cancel an already-authorized request.
