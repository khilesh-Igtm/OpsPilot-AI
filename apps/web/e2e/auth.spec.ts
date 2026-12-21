import { chromium, expect, test, type Page } from "@playwright/test";

const signInPage = "/sign-in?next=%2Faccount";
const workspaceURL = "/api/connections/google";
const testOrigin = "http://127.0.0.1:13132";

async function connectVoiceWorkspace(page: Page) {
  await setFixtureCookie(page, "fixture-gmail", "enabled");
  await setFixtureCookie(page, "fixture-calendar", "enabled");
  await setFixtureCookie(page, "fixture-approvals", "enabled");
  await page.route("https://accounts.google.com/**", (route) => route.fulfill({
    status: 303, headers: { location: `${testOrigin}${workspaceURL}/callback?state=workspace-test&code=synthetic` },
  }));
  await signIn(page);
  const grantGmail = page.getByRole("button", { name: "Grant Gmail read access" });
  const disconnect = page.getByRole("button", { name: "Disconnect Google Workspace" });
  await expect(grantGmail.or(disconnect).first()).toBeVisible();
  if (await disconnect.isVisible()) {
    await disconnect.click();
    await expect(disconnect).toHaveCount(0);
  }
  await grantGmail.click();
  await page.getByRole("button", { name: "Connect Calendar availability" }).click();
  await page.getByRole("button", { name: "Grant Calendar event read access" }).click();
  await page.getByRole("button", { name: "Grant Gmail send access" }).click();
  return page.getByRole("region", { name: "Voice commands" });
}

async function mockSpeech(page: Page, mode: "success" | "denied" | "silence" | "unsupported" | "timeout" | "provider") {
  if (["silence", "provider"].includes(mode)) await setFixtureCookie(page, "fixture-speech", mode);
  await page.addInitScript((mode) => {
    if (mode === "unsupported") {
      Object.defineProperty(window, "MediaRecorder", { value: undefined });
      return;
    }
    Object.defineProperty(navigator.mediaDevices, "getUserMedia", { value: async () => {
      if (mode === "denied") throw new DOMException("Denied", "NotAllowedError");
      if (mode === "timeout") return new Promise(() => undefined);
      return { getTracks: () => [{ stop: () => { document.body.dataset.microphoneAborted = "yes"; } }] };
    } });
    class MockRecorder {
      state = "inactive";
      ondataavailable?: (event: { data: Blob }) => void;
      onstop?: () => void;
      start() { this.state = "recording"; }
      stop() {
        this.state = "inactive";
        const wav = new DataView(new ArrayBuffer(6444));
        for (const [offset, tag] of [[0, "RIFF"], [8, "WAVE"], [12, "fmt "], [36, "data"]] as const) {
          [...tag].forEach((letter, index) => wav.setUint8(offset + index, letter.charCodeAt(0)));
        }
        wav.setUint32(4, 6436, true);
        wav.setUint32(16, 16, true);
        wav.setUint16(20, 1, true);
        wav.setUint16(22, 1, true);
        wav.setUint32(24, 16000, true);
        wav.setUint32(28, 32000, true);
        wav.setUint16(32, 2, true);
        wav.setUint16(34, 16, true);
        wav.setUint32(40, 6400, true);
        for (let i = 44; i < wav.byteLength; i += 2) wav.setInt16(i, 500, true);
        this.ondataavailable?.({ data: new Blob([wav], { type: "audio/wav" }) });
        this.onstop?.();
      }
    }
    Object.defineProperty(window, "MediaRecorder", { value: MockRecorder });
  }, mode);
}

test("voice reviews editable speech and uses the existing read and approval routes", async ({ page }) => {
  await mockSpeech(page, "success");
  const panel = await connectVoiceWorkspace(page);
  const calls: string[] = [];
  let synthesisCalls = 0;
  let transcriptionCalls = 0;
  await page.route("**/api/v1/speech/transcribe", async (route) => {
    transcriptionCalls++;
    expect(route.request().postDataBuffer()?.subarray(0, 4).toString()).toBe("RIFF");
    await route.continue();
  });
  await page.route("**/api/v1/speech/synthesize", async (route) => {
    synthesisCalls++;
    expect(route.request().postDataJSON()).toEqual({ cue: "gmail_results" });
    await route.continue();
  });
  page.on("request", (request) => {
    if (request.method() === "POST" && /\/(workflows|approvals|approve)$/.test(request.url())) calls.push(request.url());
  });
  await panel.getByRole("button", { name: "Record command" }).click();
  await expect(panel.getByText("Recording…")).toBeVisible();
  await panel.getByRole("button", { name: "Cancel recording" }).click();
  await expect(page.locator("body")).toHaveAttribute("data-microphone-aborted", "yes");
  await expect(panel.getByLabel("Command transcript")).toHaveValue("");
  expect(transcriptionCalls).toBe(0);
  await panel.getByRole("button", { name: "Record command" }).click();
  await panel.getByRole("button", { name: "Stop recording" }).click();
  await expect(panel.getByLabel("Command transcript")).toHaveValue("Summarize unread");
  expect(calls).toEqual([]);
  expect(transcriptionCalls).toBe(1);
  await panel.getByLabel("Command transcript").fill("Find follow-ups");
  await page.route("**/api/v1/gmail/workflows", async (route) => {
    expect(route.request().postDataJSON()).toEqual({ action: "follow_ups" });
    await new Promise((resolve) => setTimeout(resolve, 150));
    await route.continue();
  });
  await panel.getByRole("button", { name: "Submit command" }).dblclick();
  await expect(panel.getByText(/Backend workflow 12.5 ms/)).toBeVisible();
  expect(calls).toHaveLength(1);
  await panel.getByRole("button", { name: "Play response", exact: true }).click();
  await expect(panel.getByText("Playing spoken response…")).toBeVisible();
  expect(synthesisCalls).toBe(1);
  await panel.getByRole("button", { name: "Pause", exact: true }).click();
  await expect(panel.getByText("Playback paused.")).toBeVisible();
  await panel.getByRole("button", { name: "Resume", exact: true }).click();
  await panel.getByRole("button", { name: "Stop playback" }).click();
  await panel.getByRole("button", { name: "Replay response" }).click();
  await expect(panel.getByText("Playing spoken response…")).toBeVisible();
  expect(synthesisCalls).toBe(1);
  await panel.getByRole("button", { name: "Select for scheduling reply" }).click();
  await panel.getByLabel("Meeting date for slots or a scheduling reply").fill("2090-03-08");
  await panel.getByLabel("Confirm the selected date").check();
  await panel.getByLabel("Command transcript").fill("Draft reply with available times");
  await page.route("**/api/v1/calendar/workflows", async (route) => {
    expect(route.request().postDataJSON()).toMatchObject({
      action: "email_proposal", target: "example-one", day: "2090-03-08", confirm_window: true,
    });
    await route.continue();
  });
  await panel.getByRole("button", { name: "Submit command" }).click();
  await expect(panel.getByLabel("Local scheduling reply")).toHaveValue("Would 11:00 UTC work?");
  await panel.getByRole("button", { name: "Review scheduling reply in approvals" }).click();
  await expect(page.getByRole("region", { name: "Workspace approvals" }).getByRole("button", { name: "Stage proposal" })).toBeVisible();
  await panel.getByLabel("Command transcript").fill("Approve and execute");
  await panel.getByRole("button", { name: "Submit command" }).click();
  await expect(panel.getByRole("alert")).toContainText("supported read or proposal command");
  expect(calls).toHaveLength(2);
  await page.unroute("**/api/v1/gmail/workflows");
  await page.route("**/api/v1/gmail/workflows", (route) => route.abort());
  await panel.getByLabel("Command transcript").fill("Summarize unread");
  await panel.getByRole("button", { name: "Submit command" }).click();
  await expect(panel.getByRole("alert")).toContainText("Workspace could not be reached");
  await page.getByRole("button", { name: "Disconnect Google Workspace" }).click();
  await expect(panel).toHaveCount(0);
});

for (const [mode, message] of [
  ["denied", "Allow microphone access"],
  ["silence", "No speech was recognized"],
  ["unsupported", "Microphone recording is unavailable"],
  ["timeout", "Speech took too long"],
  ["provider", "Speech could not finish"],
] as const) {
  test(`voice uses text fallback after ${mode}`, async ({ page }) => {
    await mockSpeech(page, mode);
    const panel = await connectVoiceWorkspace(page);
    if (mode === "timeout") await page.clock.install();
    await panel.getByRole("button", { name: "Record command" }).click();
    if (mode === "silence" || mode === "provider") await panel.getByRole("button", { name: "Stop recording" }).click();
    if (mode === "timeout") {
      await expect(panel.getByText("Preparing the microphone…")).toBeVisible();
      await page.clock.fastForward(20_001);
    }
    await expect(panel.getByRole("alert")).toContainText(message);
    await panel.getByLabel("Command transcript").fill("Today's agenda");
    await panel.getByRole("button", { name: "Submit command" }).click();
    await expect(panel.getByText(/Backend workflow 18.2 ms/)).toBeVisible();
    await page.getByRole("button", { name: "Disconnect Google Workspace" }).click();
    await expect(panel).toHaveCount(0);
  });
}

test("live microphone smoke with a synthetic command", async ({ page }) => {
  test.skip(process.env.OPSPILOT_LIVE_MICROPHONE !== "1", "Requires explicit opt-in and a physical microphone");
  test.setTimeout(90_000);
  const panel = await connectVoiceWorkspace(page);
  await expect(panel).toBeVisible();
  // The operator clicks Record command, grants permission, and speaks the test phrase.
  await expect(panel.getByLabel("Command transcript")).toHaveValue(/summarize unread/i, { timeout: 60_000 });
  await panel.getByRole("button", { name: "Submit command" }).click();
  await expect(panel.getByText(/Gmail returned 1 matching messages/)).toBeVisible();
  await panel.getByRole("button", { name: "Play response", exact: true }).click();
  await expect(panel.getByText(/Synthesis start \d+ ms/)).toBeVisible();
});

test("uploads captured microphone frames using native MediaRecorder", async () => {
  const browser = await chromium.launch({
    channel: process.env.OPSPILOT_VOICE_TEST_CHANNEL,
    args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
  });
  try {
    const page = await browser.newPage({ baseURL: testOrigin });
    await setFixtureCookie(page, "fixture-speech", "free");
    const panel = await connectVoiceWorkspace(page);
    await expect(panel.getByText("Free Tier development test.")).toBeVisible();
    await panel.getByRole("button", { name: "Record command" }).click();
    await expect(panel.getByText("Recording…")).toBeVisible();
    // The fake input still needs time to produce actual recorder frames.
    await new Promise((resolve) => setTimeout(resolve, 400));
    const captured = page.waitForResponse((response) => response.url().endsWith("/speech/transcribe"));
    await panel.getByRole("button", { name: "Stop recording" }).click();
    const response = await captured;
    expect(response.status()).toBe(200);
    expect(response.headers()["cache-control"]).toContain("no-store");
    expect(await response.json()).toEqual({ text: "Summarize unread" });
    await expect(panel.getByLabel("Command transcript")).toHaveValue("Summarize unread");
    await page.getByRole("button", { name: "Disconnect Google Workspace" }).click();
  } finally {
    await browser.close();
  }
});

test("reviews the exact approval version before an explicit demo decision", async ({ page }) => {
  await setFixtureCookie(page, "fixture-approvals", "enabled");
  await signIn(page);
  const panel = page.getByRole("region", { name: "Workspace approvals" });
  await panel.getByRole("button", { name: "Prepare proposal" }).click();
  await panel.getByLabel("To (comma-separated)").fill("recipient@example.test");
  await panel.getByLabel("Subject").fill("Synthetic subject");
  await panel.getByLabel("Message body").fill("<img src=x> original");
  await panel.getByRole("button", { name: "Stage proposal" }).click();
  const submitted = page.waitForResponse((response) => response.url().endsWith("/api/v1/approvals") && response.request().method() === "POST");
  await panel.getByRole("button", { name: "Submit for review" }).click();
  const response = await submitted;
  expect(response.headers()["cache-control"]).toContain("no-store");
  expect(await response.text()).not.toContain("synthetic-upstream-only");
  await expect(panel.getByText("<img src=x> original", { exact: true })).toBeVisible();
  await expect(panel.locator("img")).toHaveCount(0);
  await expect(panel.getByRole("button", { name: "Approve and execute" })).toBeDisabled();
  await panel.getByRole("button", { name: "Edit", exact: true }).click();
  await panel.getByLabel("Message body").fill("Revised body");
  await panel.getByRole("button", { name: "Save edit for review" }).click();
  await expect(panel.getByText(/Version 2/)).toBeVisible();
  await expect(panel.getByText("Revised body")).toBeVisible();
  await panel.getByLabel("I approve this exact version").check();
  await panel.getByRole("button", { name: "Approve and execute" }).click();
  await expect(panel.getByRole("heading", { name: "Send email · succeeded · Demo" })).toBeVisible();
  await expect(panel.getByRole("button", { name: "Approve and execute" })).toHaveCount(0);
});

test("raises Calendar event consent and opens a local proposal from Gmail", async ({ page }) => {
  await setFixtureCookie(page, "fixture-gmail", "enabled");
  await setFixtureCookie(page, "fixture-calendar", "enabled");
  await signIn(page);
  const workspace = page.getByRole("region", { name: "Google Workspace" });
  await page.route("https://accounts.google.com/**", (route) => route.fulfill({
    status: 303, headers: { location: `${testOrigin}${workspaceURL}/callback?state=workspace-test&code=synthetic` },
  }));
  await workspace.getByRole("button", { name: "Grant Gmail read access" }).click();
  const gmail = page.getByRole("region", { name: "Gmail follow-ups" });
  await expect(gmail).toBeVisible();
  await workspace.getByRole("button", { name: "Grant Calendar event read access" }).click();
  const calendar = page.getByRole("region", { name: "Calendar agent" });
  await expect(calendar).toBeVisible();
  await gmail.getByRole("button", { name: "Summarize unread" }).click();
  await gmail.getByRole("button", { name: "Plan a meeting" }).click();
  await calendar.getByLabel("Date", { exact: true }).fill("2090-03-08");
  const path = "/api/v1/calendar/workflows";
  expect((await page.request.post(path, { data: { action: "day" } })).status()).toBe(403);
  const received = page.waitForResponse((response) => response.url().endsWith(path));
  await calendar.getByRole("button", { name: "Draft reply with available times" }).click();
  const response = await received;
  expect(response.headers()["cache-control"]).toContain("no-store");
  expect(await response.text()).not.toContain("synthetic-upstream-only");
  await expect(calendar.getByLabel("Local proposal")).toHaveValue("Would 11:00 UTC work?");
  await expect(calendar.getByText("<img src=x> Synthetic agenda", { exact: true })).toBeVisible();
  await expect(calendar.locator("img")).toHaveCount(0);
  await workspace.getByRole("button", { name: "Disconnect Google Workspace" }).click();
  await expect(calendar).toHaveCount(0);
});

test("upgrades Gmail read access and shows private grounded follow-ups", async ({ page }) => {
  await setFixtureCookie(page, "fixture-gmail", "enabled");
  await signIn(page);
  expect(await (await page.request.get(workspaceURL)).json()).toMatchObject({
    gmail_agent_enabled: true,
    gmail_readonly: false,
  });
  const workspace = page.getByRole("region", { name: "Google Workspace" });
  await expect(workspace.getByRole("button", { name: "Grant Gmail read access" })).toBeVisible();
  await page.route("https://accounts.google.com/**", (route) =>
    route.fulfill({
      status: 303, headers: { location: `${testOrigin}${workspaceURL}/callback?state=workspace-test&code=synthetic` },
    }),
  );
  await workspace.getByRole("button", { name: "Grant Gmail read access" }).click();
  const gmail = page.getByRole("region", { name: "Gmail follow-ups" });
  const missingProof = await page.request.post("/api/v1/gmail/workflows", { data: { action: "unread" } });
  expect(missingProof.status()).toBe(403);
  const response = page.waitForResponse((entry) => entry.url().endsWith("/api/v1/gmail/workflows"));
  await gmail.getByRole("button", { name: "Find follow-ups" }).click();
  const returned = await response;
  expect(returned.headers()["cache-control"]).toContain("no-store");
  expect(await returned.text()).not.toContain("synthetic-upstream-only");
  await expect(gmail.getByText("Possible follow-up on your last sent message")).toBeVisible();
  await expect(gmail.getByText("<img src=x onerror=alert(1)> Review the estimate", { exact: true })).toBeVisible();
  await expect(gmail.locator("img")).toHaveCount(0);
  await setFixtureCookie(page, "fixture-gmail-error", "reconnect");
  await gmail.getByRole("button", { name: "Find follow-ups" }).click();
  await expect(gmail.getByRole("button", { name: "Reconnect Gmail read access" })).toBeVisible();
  await expect(gmail.getByText("Synthetic proposal")).toHaveCount(0);
  await workspace.getByRole("button", { name: "Disconnect Google Workspace" }).click();
  await expect(gmail).toHaveCount(0);
});

async function signIn(page: Page) {
  await page.goto(signInPage);
  await page.getByRole("button", { name: "Continue with Google" }).click();
  await expect(page.getByText("browser@example.test")).toBeVisible();
}

test("dashboard metrics, filtering, audit details and responsive navigation", async ({ page }, testInfo) => {
  await setFixtureCookie(page, "fixture-dashboard", "enabled");
  await signIn(page);
  const overview = page.getByRole("region", { name: "Overview" });
  const history = page.getByRole("region", { name: "Execution history" });
  await expect(overview.getByText("gmail unread", { exact: true })).toBeVisible();
  await page.getByRole("navigation", { name: "Dashboard", exact: true }).getByRole("link", { name: "Execution history" }).click();
  await history.getByLabel("Source").selectOption("approval");
  await expect(history.getByText("No executions match this view.")).toBeVisible();
  await history.getByLabel("Source").selectOption("workspace");
  await history.getByRole("button", { name: "gmail unread" }).click();
  await expect(history.getByText("gmail search · completed")).toBeVisible();
  const audit = page.getByRole("region", { name: "Audit log" });
  await expect(audit.getByText("workspace · succeeded")).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: testInfo.outputPath("dashboard-desktop.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("navigation", { name: "Dashboard", exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: testInfo.outputPath("dashboard-mobile.png") });
});

async function setFixtureCookie(page: Page, name: string, value: string) {
  await page.context().addCookies([{ url: "http://127.0.0.1:13132", name, value, httpOnly: true }]);
}

async function revalidate(page: Page) {
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
}

async function broadcast(page: Page) {
  await page.evaluate(() => {
    const channel = new BroadcastChannel("opspilot-auth");
    channel.postMessage("session-changed");
    channel.close();
  });
}

function deferred() {
  let release!: () => void;
  const promise = new Promise<void>((resolve) => { release = resolve; });
  return { promise, release };
}


test("protected routing, cookie forwarding, account display, and logout", async ({ page }) => {
  await page.goto("/account");
  await expect(page).toHaveURL(/\/sign-in\?/);
  await page.getByRole("button", { name: "Continue with Google" }).click();
  await expect(page).toHaveURL("/account");
  await expect(page.getByText("browser@example.test")).toBeVisible();
  const cookies = await page.context().cookies();
  expect(cookies.find(({ name }) => name === "opspilot_session")?.httpOnly).toBe(true);
  expect(cookies.some(({ name }) => name === "opspilot_oauth")).toBe(false);
  expect(await page.evaluate(() => document.cookie)).not.toContain("opspilot_session");
  expect((await page.request.post("/api/auth/logout", {
    headers: { Origin: "https://evil.test", "X-CSRF-Token": "synthetic-csrf" },
  })).status()).toBe(403);
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/sign-in\?/);
  expect((await page.request.get("/api/auth/me")).status()).toBe(401);
});

test("connects Workspace permissions incrementally and disconnects without ending login", async ({ page }) => {
  await signIn(page);
  const workspace = page.getByRole("region", { name: "Google Workspace" });
  await expect(workspace.getByText("Disconnected", { exact: true })).toHaveCount(2);
  await page.route("https://accounts.google.com/o/oauth2/v2/auth?*", async (route) => {
    await route.fulfill({
      status: 303, headers: { location: `${testOrigin}${workspaceURL}/callback?state=workspace-test&code=synthetic` },
    });
  });
  await workspace.getByRole("button", { name: "Connect Gmail metadata" }).click();
  await expect(workspace.getByText("Connected", { exact: true })).toHaveCount(1);
  await workspace.getByRole("button", { name: "Connect Calendar availability" }).click();
  await expect(workspace.getByText("Connected", { exact: true })).toHaveCount(2);
  await workspace.getByRole("button", { name: "Disconnect Google Workspace" }).click();
  await expect(workspace.getByText("Disconnected", { exact: true })).toHaveCount(2);
  await expect(page.getByText("browser@example.test")).toBeVisible();
});

test("handles denied Workspace consent and rejects proxy bypass attempts", async ({ page }) => {
  await signIn(page);
  const workspace = page.getByRole("region", { name: "Google Workspace" });
  expect((await page.request.post(workspaceURL + "/authorize/gmail", {
    headers: { Origin: testOrigin },
  })).status()).toBe(403);
  await page.route("https://accounts.google.com/o/oauth2/v2/auth?*", async (route) => {
    await route.fulfill({
      status: 303, headers: { location: `${testOrigin}${workspaceURL}/callback?state=workspace-test&error=access_denied` },
    });
  });
  await workspace.getByRole("button", { name: "Connect Gmail metadata" }).click();
  await expect(workspace.getByRole("alert")).toContainText("consent was declined");
  await setFixtureCookie(page, "fixture-workspace", "external");
  await workspace.getByRole("button", { name: "Connect Gmail metadata" }).click();
  await expect(workspace.getByText("Google Workspace could not complete the request. Try again.")).toBeVisible();
  await expect(page).toHaveURL(/\/account\?workspace=denied$/);
});

test("invalid callback stays on the trusted app and shows an error", async ({ page }) => {
  await page.goto("/api/auth/google/callback?state=bad&next=https://evil.test");
  await expect(page).toHaveURL("/sign-in?auth=invalid");
  await expect(page.getByRole("alert").filter({ hasText: "invalid or expired" })).toBeVisible();
  expect((await page.request.get("/api/auth/google/profile")).status()).toBe(404);
});

test("lists sessions, confirms revocation and signs out of all devices", async ({ page }) => {
  let activityRequests = 0;
  page.on("request", (request) => {
    if (request.url().endsWith("/api/auth/activity")) activityRequests += 1;
  });
  await signIn(page);
  await expect(page.getByText("This session", { exact: true })).toBeVisible();
  await expect(page.getByText("Session 00000002", { exact: true })).toBeVisible();
  await expect(page.getByText("Last active").first()).toBeVisible();
  expect(activityRequests).toBe(0);

  const revoke = page.getByRole("button", { name: "Sign out session 00000002" });
  page.once("dialog", (dialog) => dialog.dismiss());
  await revoke.click();
  await expect(revoke).toBeVisible();
  page.once("dialog", (dialog) => dialog.accept());
  await revoke.click();
  await expect(page.getByRole("status").filter({ hasText: "Session signed out." })).toBeVisible();
  await expect(revoke).toHaveCount(0);
  expect(activityRequests).toBeGreaterThan(0);

  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Sign out of all devices" }).click();
  await expect(page).toHaveURL(/\/sign-in\?/);
  expect((await page.request.get("/api/auth/me")).status()).toBe(401);
});

test("returns to sign-in when the session expires after the account loads", async ({ page }) => {
  await signIn(page);
  await expect(page.getByText("This session", { exact: true })).toBeVisible();
  await setFixtureCookie(page, "fixture-auth", "expired");
  await page.keyboard.press("Tab");
  await expect(page).toHaveURL(/\/sign-in\?/);
});

test("same-origin proxy forwards authorization results and drops identity assertions", async ({ page }) => {
  const foreign = "00000000-0000-4000-8000-000000000003";
  const forged = {
    "X-User-Id": foreign,
    "X-Forwarded-User": foreign,
    "X-Role": "synthetic-role",
    Authorization: "Bearer synthetic-identity",
  };
  const sessions = "/api/auth/sessions";
  const anonymous = await page.request.get(sessions, { headers: forged });
  expect(anonymous.status()).toBe(401);
  expect(anonymous.headers()["cache-control"]).toContain("no-store");
  expect((await page.request.post(sessions)).status()).toBe(405);
  const malformed = await page.request.delete(`${sessions}/${foreign.replaceAll("-", "")}`);
  expect(malformed.status()).toBe(404);
  expect(await malformed.json()).toEqual({ detail: "Not found" });

  await signIn(page);
  await expect(page).toHaveURL("/account");
  const me = await page.request.get("/api/auth/me", { headers: forged });
  expect(me.status()).toBe(200);
  const identity = await me.json();
  expect(identity.user.email).toBe("browser@example.test");

  const target = `${sessions}/${foreign}`;
  const origin = new URL(page.url()).origin;
  expect((await page.request.delete(target, { headers: { Origin: origin } })).status()).toBe(403);
  const denied = await page.request.delete(target, {
    headers: { ...forged, Origin: origin, "X-CSRF-Token": identity.csrf_token },
  });
  expect(denied.status()).toBe(404);
  expect(await denied.json()).toEqual({ detail: "Session not found" });
  expect(denied.headers()["cache-control"]).toContain("no-store");
});

test("public navigation, return destination, refresh, and guest-only sign-in", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("link", { name: "Sign in" })).toBeVisible();
  await page.getByRole("link", { name: "Sign in" }).click();
  await expect(page).toHaveURL(signInPage);
  await page.getByRole("button", { name: "Continue with Google" }).click();
  await expect(page.getByText("browser@example.test")).toBeVisible();
  await expect(page).toHaveURL("/account");
  const current = await page.request.get("/api/auth/me");
  expect(current.headers()["x-session-activity-interval"]).toBe("19");

  const document = await page.reload();
  expect(document?.headers()["cache-control"]).toContain("no-store");
  expect(document?.headers()["cache-control"]).toContain("private");
  expect(await document?.text()).not.toContain("browser@example.test");
  await expect(page.getByText("browser@example.test")).toBeVisible();

  await page.goto(signInPage);
  await expect(page).toHaveURL("/account");
  await page.getByRole("link", { name: "System status" }).click();
  await expect(page.getByRole("link", { name: "Your account" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Sign in" })).toHaveCount(0);
  await page.getByRole("link", { name: "Your account" }).click();
  await expect(page.getByText("browser@example.test")).toBeVisible();
});

test("return paths reject external, encoded, malformed, duplicate, and loop destinations", async ({ page }) => {
  await signIn(page);
  for (const next of [
    "https://evil.test/account", "//evil.test/account", "/\\evil.test/account",
    "%2f%2fevil.test/account", "/account%2f..%2fsign-in", "/sign-in",
    "/account?next=//evil.test", "/account#fragment", "/api/auth/google/login",
    "javascript:alert(1)", "/account\n",
  ]) {
    const response = await page.request.get("/sign-in?" + new URLSearchParams({ next }), { maxRedirects: 0 });
    expect(response.status()).toBe(307);
    expect(response.headers().location).toBe("/account");
  }
  const duplicate = await page.request.get("/sign-in?next=%2Faccount&next=//evil.test", { maxRedirects: 0 });
  expect(duplicate.headers().location).toBe("/account");
});

test("same-origin tabs revalidate after login and logout", async ({ page, context }) => {
  const second = await context.newPage();
  await second.goto("/");
  await expect(second.getByRole("link", { name: "Sign in" })).toBeVisible();
  await signIn(page);
  await expect(second.getByRole("link", { name: "Your account" })).toBeVisible();
  await second.getByRole("link", { name: "Your account" }).click();
  await expect(second.getByText("browser@example.test")).toBeVisible();

  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page.getByText("You’ve signed out.")).toBeVisible();
  await expect(second).toHaveURL(/\/sign-in\?/);
  await expect(second.getByText("browser@example.test")).toHaveCount(0);
});

for (const invalid of ["revoked", "disabled"]) {
  test(`a ${invalid} account session loses access on revalidation`, async ({ page }) => {
    await signIn(page);
    await setFixtureCookie(page, "fixture-auth", invalid);
    await revalidate(page);
    await expect(page.getByText("Your session ended. Sign in again to continue.")).toBeVisible();
    await expect(page.getByText("browser@example.test")).toHaveCount(0);
  });
}

test("server 503 preserves the cookie and a retry recovers", async ({ page }) => {
  await signIn(page);
  await setFixtureCookie(page, "fixture-auth", "unavailable");
  await page.reload();
  await expect(page).toHaveURL("/account");
  await expect(page.getByRole("main").getByRole("alert")).toHaveText("Authentication is temporarily unavailable.");
  await expect(page.getByText("browser@example.test")).toHaveCount(0);
  expect((await page.context().cookies()).some(({ name }) => name === "opspilot_session")).toBe(true);
  await setFixtureCookie(page, "fixture-auth", "ok");
  await page.getByRole("link", { name: "Try again" }).click();
  await expect(page.getByText("browser@example.test")).toBeVisible();
});

test("proxy replaces a non-contract upstream error body and drops its cookie", async ({ page }) => {
  await setFixtureCookie(page, "fixture-auth", "upstream-detail");
  const result = await page.request.get("/api/auth/me");
  expect(result.status()).toBe(503);
  expect(result.headers()["cache-control"]).toContain("no-store");
  expect(result.headers()["set-cookie"]).toBeUndefined();
  expect(await result.json()).toEqual({ detail: "Authentication unavailable" });
});

test("browser revalidation distinguishes a refused check, malformed responses, and network failure", async ({ page }) => {
  await signIn(page);
  for (const [mode, text] of [
    ["forbidden", "The request was refused."],
    ["malformed", "Authentication returned an unexpected response."],
    ["unexpected", "Authentication returned an unexpected response."],
  ]) {
    await setFixtureCookie(page, "fixture-auth", mode);
    await revalidate(page);
    await expect(page.getByRole("main").getByRole("alert")).toContainText(text);
    await expect(page.getByText("browser@example.test")).toHaveCount(0);
    await expect(page.getByText("untrusted@example.test")).toHaveCount(0);
  }
  await page.route("**/api/auth/me", (route) => route.abort());
  await revalidate(page);
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Could not reach authentication.");
  await expect(page).toHaveURL("/account");
  await page.unroute("**/api/auth/me");
  await setFixtureCookie(page, "fixture-auth", "ok");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("browser@example.test")).toBeVisible();
});

test("a refused logout leaves the verified UI and allows an explicit retry", async ({ page }) => {
  await signIn(page);
  await page.route("**/api/auth/logout", async (route) => {
    await route.continue({ headers: { ...route.request().headers(), "x-csrf-token": "synthetic-invalid" } });
  });
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("The request was refused.");
  await expect(page.getByText("browser@example.test")).toBeVisible();
  await page.unroute("**/api/auth/logout");
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page.getByText("You’ve signed out.")).toBeVisible();
});

test("an older identity response cannot replace a revalidated account", async ({ page, context }) => {
  await signIn(page);
  const sender = await context.newPage();
  await sender.goto("/");
  const snapshot = deferred();
  const send = deferred();
  await page.route("**/api/auth/me", async (route) => {
    const response = await route.fetch();
    snapshot.release();
    await send.promise;
    await route.fulfill({ response }).catch(() => {});
  }, { times: 1 });
  await revalidate(page);
  await snapshot.promise;
  await expect(page.getByText("browser@example.test")).toHaveCount(0);
  await setFixtureCookie(page, "opspilot_session", "synthetic-alternate");
  await broadcast(sender);
  await expect(page.getByText("alternate@example.test")).toBeVisible();
  send.release();
  await expect(page.getByText("browser@example.test")).toHaveCount(0);
  const alternate = await page.request.get("/api/auth/me");
  expect(alternate.headers()["cache-control"]).toContain("no-store");
  expect((await alternate.json()).user.email).toBe("alternate@example.test");
});

test("cached history and an in-flight session list cannot restore a signed-out view", async ({ page }) => {
  await signIn(page);
  await page.goto("/");
  await expect(page.getByRole("link", { name: "Your account" })).toBeVisible();
  const started = deferred();
  const finish = deferred();
  await page.route("**/api/auth/sessions", async (route) => {
    const response = await route.fetch();
    started.release();
    await finish.promise;
    await route.fulfill({ response }).catch(() => {});
  }, { times: 1 });
  await page.goto("/account");
  await expect(page.getByText("browser@example.test")).toBeVisible();
  await started.promise;
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page.getByText("You’ve signed out.")).toBeVisible();
  finish.release();
  await page.goBack();
  await expect(page).toHaveURL("/");
  await expect(page.getByRole("link", { name: "Sign in" })).toBeVisible();
  await page.goForward();
  await expect(page).toHaveURL(/\/sign-in\?/);
  await expect(page.getByText("browser@example.test")).toHaveCount(0);
  await page.goto("/account");
  await expect(page).toHaveURL(signInPage);
  await expect(page.getByText("This session", { exact: true })).toHaveCount(0);
});

test("anonymous contexts cannot reuse another account page or identity response", async ({ page, browser }) => {
  await signIn(page);
  const anonymous = await browser.newContext();
  try {
    const newTab = await anonymous.newPage();
    await newTab.goto("/account");
    await expect(newTab).toHaveURL(signInPage);
    await expect(newTab.getByText("browser@example.test")).toHaveCount(0);
    const result = await newTab.request.get("/api/auth/me");
    expect(result.status()).toBe(401);
    expect(result.headers()["cache-control"]).toContain("no-store");
  } finally {
    await anonymous.close();
  }
});

test("a parked account hides before cached restoration and waits for fresh identity", async ({ page }) => {
  await signIn(page);
  const parked = await page.evaluate(() => {
    window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true }));
    const profile = Array.from(document.querySelectorAll("p")).find((node) =>
      node.textContent === "browser@example.test",
    );
    return !profile || profile.getClientRects().length === 0;
  });
  expect(parked).toBe(true);
  await setFixtureCookie(page, "fixture-auth", "revoked");

  const started = deferred();
  const finish = deferred();
  await page.route("**/api/auth/me", async (route) => {
    started.release();
    await finish.promise;
    await route.continue();
  }, { times: 1 });
  await revalidate(page);
  await started.promise;
  await expect(page.getByText("Checking your session…")).toBeVisible();
  await expect(page.getByText("browser@example.test")).toBeHidden();
  finish.release();
  await expect(page).toHaveURL(/\/sign-in\?/);
});
