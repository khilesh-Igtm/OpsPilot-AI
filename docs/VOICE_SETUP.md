# Phase 3.5 voice commands

## Local Free Tier test

Find the project for the existing `OPSPILOT_GEMINI_API_KEY` in [Google AI Studio](https://aistudio.google.com/api-keys). Verify that AI Studio shows **Free** and that the exact project has Cloud Billing disabled. Model metadata confirms visibility, while billing status comes from the project. Use synthetic commands and test-only Workspace data. Keep the local API and frontend bound to loopback. [Google's billing check](https://docs.cloud.google.com/billing/docs/how-to/verify-billing-enabled) · [Gemini data use](https://aistudio.google.com/docs/terms)

After verifying billing status, set these values in the ignored root `.env` for Compose, or in `apps/api/.env` for a host-run API. Keep the existing Gemini key and text model configuration.

```dotenv
OPSPILOT_SPEECH_PROVIDER=gemini-free-local
OPSPILOT_SPEECH_FREE_TIER_VERIFIED=true
OPSPILOT_SPEECH_PAID_APPROVED=false
OPSPILOT_SPEECH_GEMINI_API_KEY=
```

This mode uses the existing Gemini key. It requires `OPSPILOT_AUTH_LOCAL_DEVELOPMENT=true`, a loopback frontend origin, and demo mode off. The flag records the operator's billing check. Recheck the project when rotating keys, and disable this mode before changing its billing status. The browser shows a synthetic-test notice.

From the repo root, apply the updated Compose environment and verify API health.

```powershell
docker compose up -d --build --wait api
Invoke-RestMethod http://127.0.0.1:8000/health
```

Run the optional live smoke only after that billing check. This PowerShell example uses Windows' installed speech synthesizer to create the phrase “Summarize unread” in a temporary file that it removes. The CLI outputs only pass/fail and the synthesized WAV byte count.

```powershell
$syntheticWav = powershell.exe -NoProfile -Command {
    Add-Type -AssemblyName System.Speech
    $voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $clip = [System.IO.Path]::GetTempFileName()
    try {
        $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
            16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
            [System.Speech.AudioFormat.AudioChannel]::Mono)
        $voice.SetOutputToWaveFile($clip, $format)
        $voice.Speak('Summarize unread')
        $voice.SetOutputToNull()
        [Convert]::ToBase64String([System.IO.File]::ReadAllBytes($clip))
    } finally {
        $voice.Dispose()
        Remove-Item -LiteralPath $clip -Force
    }
}
$syntheticWav | docker compose exec -T api .venv/bin/python -m app.speech_smoke --live
```

## Enable hosted speech after approval

Hosted speech starts disabled. Before enabling it, approve the paid Gemini project, retention and regional requirements, customer disclosure and project budget. Use a dedicated Gemini key for speech and keep billing separate from Workspace OAuth and the general Gemini key. Keep demo mode off on the instance that provides live speech. In the ignored root `.env` for Compose, or `apps/api/.env` for a host-run API, set the following values after approval.

```dotenv
OPSPILOT_SPEECH_PROVIDER=gemini
OPSPILOT_SPEECH_PAID_APPROVED=true
OPSPILOT_SPEECH_GEMINI_API_KEY=<dedicated approved paid key>
```

`OPSPILOT_SPEECH_PAID_APPROVED` records operator approval. The app cannot verify your provider billing plan or contract. Restart the API after configuration. The voice integration uses no new OAuth scopes, database migration or browser key. [Provider comparison and costs](adr/0025-hosted-voice.md)

## Try it

1. Open OpsPilot on localhost or HTTPS and sign in. Connect Gmail read access or Calendar event read access. Connect Calendar availability for meeting slots and scheduling replies. [Gmail setup](GMAIL_SETUP.md) · [Calendar setup](CALENDAR_SETUP.md)
2. In **Account → Google Workspace → Voice commands**, select **Record command**, grant microphone permission, and speak a short command. Stop recording to transcribe, or cancel before uploading. Keep private email bodies, event details, and credentials out of spoken commands.
3. Check or edit the transcript before selecting **Submit command**. **Play response** speaks a short outcome through a generated voice. Pause, resume, stop or replay using the controls. The full result stays on screen.

| Command examples | Result |
| --- | --- |
| Summarize unread, Find follow-ups, Search Gmail for project | Bounded Gmail evidence from the connected account |
| Today's agenda, Tomorrow's agenda, Weekly agenda, Upcoming meetings | Calendar results in your browser time zone |
| Find meeting slots | Choose a **Meeting date**. Looks for 30-minute slots. |
| Draft reply with available times | Select an incoming Gmail result, choose a date, and follow the visual date confirmation. Produces a local scheduling reply. |

To prepare a write, open the proposal in **Workspace approvals** and make the exact-payload visual decision there. Saying “Approve and execute” is outside the command grammar. [Approval setup and production restrictions](APPROVALS_SETUP.md)

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Hosted speech is unavailable | Check the API speech status and operator configuration. Text commands still work. |
| Microphone denied or can't open | Check HTTPS or localhost, browser site permission, OS privacy settings and the input device. |
| Silence, wrong words or time limit | Speak a brief command close to the microphone. Edit any transcript errors before submitting. The browser stops around 15 seconds. |
| Speech quota, network or service errors | Check the provider project quota and connection. Try again explicitly or type the command. The service avoids automatic paid retries. |
| Playback won't start | Press Play again. Browsers can block playback after an asynchronous fetch. The current result's generated audio is reused in memory, and the written result remains visible. |
| No slot or a partial result | Check the visual evidence. A proposed slot is neither a reservation nor proof of another attendee's availability. |

The microphone signal goes to the approved Gemini speech API after recording ends. The browser, proxy and API use short-lived memory and no storage or checkpoints. Cancelling before upload discards the recording. A request already accepted by the provider can still finish. Navigation and authentication invalidation abort local work and release the microphone. Synthesized responses use fixed server phrases. Workspace excerpts, event data and local drafts never enter the speech synthesis request.

## Verification

### Phase 3.5 local verification

| Check | Result |
| --- | --- |
| Physical microphone | The operator confirmed successful browser recording with a physical microphone. |
| Live Gemini STT | Gemini Transcribe 1 returned the expected “Summarize unread” transcript for a synthetic recording. |
| Live Gemini TTS | Gemini 3.8 Flash-Lite TTS returned a valid 98,960-byte WAV for the fixed playback cue. |
| Gmail voice workflow | The operator confirmed successful use of a recorded voice command with Gmail. |
| Calendar voice workflow | The operator confirmed successful use of a recorded voice command with Calendar. |

Use the verified Free Tier project only for synthetic loopback development. Production speech requires approval of the paid project, retention and regional requirements, customer disclosure, and a dedicated speech key. External writes require exact-payload visual approval, and the production MCP write blocker remains in effect. [Voice ADR](adr/0025-hosted-voice.md#release-gates) · [Approval ADR](adr/0024-workspace-approval-ledger.md#production-transport-migration-plan) · [Open dependency advisories](SECURITY.md#open-orjson-advisories)

Automated browser tests use native Chromium recording with a virtual microphone and a synthetic speech server, alongside mocked denial, silence, provider failures and timeout cases. Backend tests mock the upstream Gemini boundary and use disposable PostgreSQL sessions to verify access checks and fixed playback inputs.

To test a physical microphone without activating a paid provider, use the opt-in Playwright smoke with the synthetic Workspace and speech server. Chrome prompts for the microphone. When the headed window opens, choose **Record command**, grant access, say “Summarize unread”, and choose **Stop recording**. The fixture returns a fixed transcript so this run verifies capture and upload, plus playback controls.

```powershell
Set-Location apps/web
npm run build
$env:OPSPILOT_LIVE_MICROPHONE = "1"
$env:OPSPILOT_VOICE_TEST_CHANNEL = "chrome"
try {
    node node_modules/@playwright/test/cli.js test --headed --workers=1 --grep "live microphone smoke"
} finally {
    Remove-Item Env:OPSPILOT_LIVE_MICROPHONE, Env:OPSPILOT_VOICE_TEST_CHANNEL -ErrorAction SilentlyContinue
}
```

After paid approval, use a dedicated account with synthetic email and events to verify actual recognition, cancellation, transcript correction, Gmail and Calendar commands, a combined scheduling proposal, and playback. Stop at the visual approval card to exercise the write boundary without sending mail or changing a calendar.

The UI records transcription from capture stop through the returned transcript. Backend workflow timing comes from a validated numeric header. Synthesis start includes the audio fetch and playback startup, and end-to-end includes transcript review and the user's decision to play. These are interaction timings. Measure provider quality, real-device latency and supported-browser coverage before rollout.

## Interview questions

1. **How is recording duration enforced server-side?** The canonical, mono, fixed-rate PCM header and exact body size determine the playback duration. Oversized or malformed bodies fail before the vendor call.
2. **Why review the transcript?** Confirmation separates a best-effort transcript from an intentional command. Recognition errors can be corrected before any Workspace request.
3. **How does speech reuse LangGraph?** A closed command grammar maps entered or recognized text to the same typed Gmail and Calendar workflow contracts.
4. **Why is TTS a closed enum?** It guarantees that the speech provider receives only server-owned outcome phrases, even if a caller crafts their own request.
5. **What authorizes an external mutation?** The existing server-side approval validates the exact visual payload revision and atomically claims execution. Recording, transcription and synthesized playback are outside that path.
