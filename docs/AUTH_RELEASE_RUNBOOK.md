# Authentication release runbook

Use the [authentication route contract](API_CONTRACTS.md#authentication-and-session-contract) for HTTP behavior and the [security baseline](SECURITY.md) for authorization rules. The [session lifecycle ADR](adr/0011-session-lifecycle.md) explains transaction ordering, expiry and retention.

## Production configuration

- Set `OPSPILOT_FRONTEND_URL` to the exact public HTTPS origin as serialized by browsers. Omit paths, trailing slash, and implicit default ports. Register `<frontend origin>/api/auth/google/callback` exactly with the Google Web OAuth client and use the same value for `OPSPILOT_GOOGLE_REDIRECT_URI`. Set the client ID and supply the client secret through the deployment secret store. Keep `OPSPILOT_SESSION_COOKIE_SECURE=true` and `OPSPILOT_AUTH_LOCAL_DEVELOPMENT=false`.
- Expose the browser routes on the single frontend origin. Next.js uses the server-only `OPSPILOT_API_URL` to reach FastAPI over the private service network. The shipped API container disables Uvicorn proxy-header interpretation and access logging. Preserve the browser's Origin and the auth response's cookie attributes and cache directives through ingress. Keep credentialed cross-origin access disabled.
- Set the database URL and pool parameters for the deployment. Align session TTL, idle timeout, activity interval, and retention across API instances and maintenance. Synchronize clocks. Budget pool connections across replicas.
- Redact callback query strings and Cookie, Set-Cookie, Authorization and CSRF headers at ingress, in traces, and in diagnostics. Keep Google tokens and keys out of deployment logs. Session tokens stay in host-only HttpOnly cookies. Production uses `__Host-` and Secure.

## Database and maintenance

Apply migrations once as a release operation and check for drift. From the project root on the local Compose stack:

```powershell
docker compose exec -T api .venv/bin/alembic upgrade head
docker compose exec -T api .venv/bin/alembic current
docker compose exec -T api .venv/bin/alembic check
docker compose exec -T api .venv/bin/python -m app.maintenance --batch-size 250
```

The expected revision is `0003_session_activity`. Test downgrades only on the disposable databases. Downgrading from `0003` to `0002` preserves existing session rows and removes activity data. Re-upgrade backfills activity from creation time and can invalidate idle sessions. Going below `0002` removes session and OAuth tables.

Schedule the maintenance command with the release image, database credentials and session policy used by the API. Start with an hourly run and tune the schedule to observed counts and workload. Each invocation handles at most the batch size per table, skips rows locked by concurrent work, and has a 30-second transaction deadline. Monitor exit status and cleanup counts. Consistently full batches indicate more work remains. Expiry and revocation are enforced on each protected request, independently of cleanup.

## Verify and troubleshoot

1. Confirm direct and same-origin health and readiness. Check the explicit Alembic revision if readiness passes while authentication returns 503.
2. Using dedicated test accounts, sign in through Google on the intended environment. Check that the callback returns to the same origin, the session cookie is Secure and HttpOnly, and identity and session responses carry no-store. Inspect attributes and statuses without copying credential values.
3. Verify two-user isolation and sign out in one of two tabs opened in the same browser profile. Confirm revalidation on the second tab and on Back or Forward. Check that a revoked or expired session returns 401. Use the disposable integration suite for destructive database or expiry exercises.
4. For 403, compare the exact browser and configured Origins and use the session's current CSRF proof. For provider errors, check the registered callback and reachability of Google's discovery, token and JWKS endpoints. For a 503, retry after the backend recovers and confirm the original valid session still works.
5. Run the documented test suites plus `uv audit --locked --python-version 3.12 --python-platform x86_64-unknown-linux-gnu` from the API directory and `npm audit --json` from the web directory. Record inaccessible advisory feeds separately from zero reported findings.

## Release boundaries

Local verification exercises the real application and a disposable PostgreSQL server. Its end-to-end OAuth test substitutes the Google transport and validates synthetic signatures. The standalone browser suite uses a synthetic FastAPI upstream. Neither exercises live Google consent or real HTTPS ingress.

Production tasks are live OAuth verification, ingress validation of HTTPS and redaction, verifying the actual scheduler and monitoring, and applying the release to the target database. An in-flight request can complete after revocation if it already passed authorization. A parked or foreground browser discovers a remote change on its next relevant revalidation or authenticated request. These limitations remain distinct from application defects found during the audit.
