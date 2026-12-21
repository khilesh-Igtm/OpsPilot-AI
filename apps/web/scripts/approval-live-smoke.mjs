import { chromium } from "@playwright/test";

const [flag, email, ...extra] = process.argv.slice(2);
if (flag !== "--confirm-dedicated-account" || extra.length || !/^[^\s@]+@[^\s@]+$/.test(email ?? "")) {
  console.error("Use --confirm-dedicated-account followed by the dedicated Workspace test email.");
  process.exit(2);
}

const kinds = new Set(["gmail_send", "gmail_reply", "calendar_create", "calendar_update", "calendar_cancel"]);
const base = "http://127.0.0.1:3000";
const browser = await chromium.launch({ headless: false });
const page = await browser.newPage();
let finish;
const completed = new Promise((resolve) => { finish = resolve; });
const deadline = setTimeout(() => finish(false), 15 * 60_000);
try {
  await page.goto(base + "/account");
  console.log("Sign in with the dedicated identity. Open Workspace approvals and follow the live checklist.");
  await page.getByText(email, { exact: true }).first().waitFor({ timeout: 180_000 });
  const failures = new Set(["failed", "uncertain", "expired"]);
  page.on("response", async (response) => {
    const url = new URL(response.url());
    if (url.origin !== base || !/^\/api\/v1\/approvals\/[0-9a-f-]{36}\/decision$/.test(url.pathname)) return;
    if (response.request().method() !== "POST" || !response.ok()) return;
    try {
      const result = await response.json();
      if (result.mode !== "live" || !kinds.has(result.kind)) return;
      if (result.status === "succeeded") {
        kinds.delete(result.kind);
        console.log(result.kind + " succeeded");
        if (!kinds.size) finish(true);
      } else if (failures.has(result.status)) {
        console.error(result.kind + " " + result.status);
        finish(false);
      }
    } catch {
      finish(false);
    }
  });
  console.log("Review each card and confirm it yourself. The runner observes sanitized statuses.");
  if (!await completed) process.exitCode = 1;
} finally {
  clearTimeout(deadline);
  await browser.close();
}
