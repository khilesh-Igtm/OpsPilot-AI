import { expect, test } from "@playwright/test";

test("protected routing, cookie forwarding, account display, and logout", async ({ page }) => {
  await page.goto("/account");
  await expect(page).toHaveURL("/");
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
  await expect(page).toHaveURL("/");
  expect((await page.request.get("/api/auth/me")).status()).toBe(401);
});

test("invalid callback stays on the trusted app and shows an error", async ({ page }) => {
  await page.goto("/api/auth/google/callback?state=bad&next=https://evil.test");
  await expect(page).toHaveURL("/?auth=invalid");
  await expect(page.getByRole("alert").filter({ hasText: "invalid or expired" })).toBeVisible();
  expect((await page.request.get("/api/auth/google/profile")).status()).toBe(404);
});

test("lists sessions, confirms revocation and signs out of all devices", async ({ page }) => {
  let activityRequests = 0;
  page.on("request", (request) => {
    if (request.url().endsWith("/api/auth/activity")) activityRequests += 1;
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Continue with Google" }).click();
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
  await expect(page).toHaveURL("/");
  expect((await page.request.get("/api/auth/me")).status()).toBe(401);
});

test("returns to sign-in when the session expires after the account loads", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Continue with Google" }).click();
  await expect(page.getByText("This session", { exact: true })).toBeVisible();
  await page.route("**/api/auth/activity", (route) => route.fulfill({ status: 401, json: {} }));
  await page.keyboard.press("Tab");
  await expect(page).toHaveURL("/");
});
