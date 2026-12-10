# Google Workspace connection setup

## Google Cloud

1. Use a dedicated Google Cloud project for Workspace authorization. Create a **Web application** OAuth client in it. Keep the sign-in client in its existing project. Google revokes grants project-wide, so a separate client in the sign-in project gives weaker isolation. [Google revocation behavior](https://developers.google.com/identity/protocols/oauth2/web-server#tokenrevoke)
2. Enable Gmail API and Google Calendar API in the Workspace project. Configure Google Auth Platform Branding, Audience and Data Access. For External Testing, add the Google accounts that will run the consent checks. [Google consent setup](https://developers.google.com/workspace/guides/configure-oauth-consent)
3. Register `http://127.0.0.1:3000/api/connections/google/callback` as an authorized redirect URI for the default local frontend origin. Use the exact configured `OPSPILOT_FRONTEND_URL` plus the callback path. Register the HTTPS equivalent for a hosted deployment.
4. Phase 3.1 uses `openid`, `https://www.googleapis.com/auth/gmail.metadata` and `https://www.googleapis.com/auth/calendar.freebusy`. The backend requests only the selected capability in each consent step. For the optional Phase 3.2 read-only upgrade and MCP requirements, see [Gmail setup](GMAIL_SETUP.md). Review Google's verification, assessment and data-use obligations before enabling external users or processing restricted data. [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes) · [Calendar scopes](https://developers.google.com/workspace/calendar/api/auth)

## Configure OpsPilot

Optional agent permissions are documented in [Gmail setup](GMAIL_SETUP.md) and [Calendar setup](CALENDAR_SETUP.md). Calendar workflow consent adds the event-read scope while retaining the separately granted availability scope.

Set `OPSPILOT_WORKSPACE_CLIENT_ID`, `OPSPILOT_WORKSPACE_CLIENT_SECRET`, and `OPSPILOT_WORKSPACE_TOKEN_KEY` in the ignored root `.env` for Compose or the ignored API `.env` for a host-run API. The encryption key is 32 random bytes encoded as 64 hex digits and must differ from the Phase 2 checkpoint key. Share it through the backend secret store across workers. Leaving all three settings blank disables the integration. Google login has its existing independent settings.

```powershell
docker compose up --build --wait api
docker compose exec -T api .venv/bin/alembic upgrade head
docker compose exec -T api .venv/bin/python -m app.maintenance --workspace --batch-size 250
```

Run maintenance periodically to remove expired consent records. The grant retains the encrypted refresh token while remote revocation is pending. Use the same encryption key until existing connections are disconnected and drained. Rotation currently requires reauthorization. If the old key is lost, revoke OpsPilot in Google's third-party access settings and coordinate local credential cleanup. Apply the same retention controls to backups. Exclude the callback query string and authorization payloads from all proxy and application logs.

## Verify and troubleshoot

Sign in with the configured account, open **Your account**, and connect Gmail metadata. Return to see Gmail connected and Calendar disconnected. Connect Calendar availability, then disconnect Google Workspace and confirm the app session stays signed in. Use a synthetic test account for live consent verification.

- **Consent declined or account mismatch.** Retry from the account page and select the same Google account used for sign-in.
- **Invalid or expired callback.** Start a new consent from the original browser and account. A newer start replaces an earlier link. Consent expires after ten minutes.
- **Insufficient scope or reconnect.** Check the test-user allowlist and selected permissions. Opening or reloading the account page checks a connected grant with Google. If Google rejects the grant or a required scope is gone, both permissions turn off and the panel offers reconnection.
- **Revocation pending.** Access is blocked locally while Google is unavailable. Retry disconnect. For revocation from the Google Account page, allow for Google propagation and then reload OpsPilot. An already open page only knows the result of its last status request.
- **Policy boundary.** Phase 3.1 stores authorization. Phase 3.2 optionally uses Gmail MCP with a separate read-only consent action and local processing. [Gmail data-use gate](GMAIL_SETUP.md#data-use-release-gate)

## Scope and Testing mode limits

- **Gmail metadata.** The grant allows headers and labels. Reading bodies or attachments, sending mail, and using Gmail search syntax in the `q` parameter require other permissions or capabilities. [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes) · [Gmail list parameters](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/list?hl=en)
- **Calendar availability.** Freebusy exposes busy intervals for the requested time range and calendars the account can query. Event titles, details, attendee lists and calendar changes are outside this permission. A calendar-level error is an unknown availability result. [Google Calendar scopes](https://developers.google.com/workspace/calendar/api/auth) · [Freebusy response](https://developers.google.com/workspace/calendar/api/v3/reference/freebusy/query)
- **External apps in Testing.** Google issues refresh tokens that expire after seven days when a grant includes these Workspace scopes. Identity-only grants have an exception. When the Workspace refresh token expires, reconnect to grant consent again. [Google token expiration](https://developers.google.com/identity/protocols/oauth2#expiration)

## Manual revocation verification

Confirm in Google Cloud Console that the login and Workspace clients are in different projects. OpsPilot validates distinct client IDs, while project placement is a Console setting. Connect Gmail and Calendar with a test account, revoke the Workspace app from Google's third-party access page, and reload OpsPilot after propagation. Expect both permissions to show disconnected with a reconnect prompt. Confirm the existing OpsPilot session and a fresh Google sign-in still work. Repeat using the in-app disconnect and check both permissions turn off. The application session is an OpsPilot session with its own expiration and logout rules. [Google revocation behavior](https://developers.google.com/identity/protocols/oauth2/web-server#tokenrevoke)

## Interview questions

1. **Why use a separate Cloud project for Workspace?** Google revocation applies across clients in a project. Separation keeps Workspace disconnect independent of sign-in consent.
2. **How does the callback prove which account granted access?** It consumes state bound to the initiating OpsPilot session. The backend then validates Google's signed ID token and nonce and matches its subject to the owner.
3. **How do we enforce incremental consent?** The request contains the selected capability and `openid`. The backend uses the returned scope set to verify the requested permissions before updating the grant.
4. **How does refresh work across workers?** A short transaction claims the owner row. The worker calls Google with the database connection released, then uses the claim to fence the result.
5. **What if Google revocation times out?** Local permission use stays blocked in `revoking`. The encrypted refresh token remains available solely to retry revocation.
