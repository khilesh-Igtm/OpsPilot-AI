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
  expect(anonymous.headers()["cache-control"]).toBe("no-store");
  expect((await page.request.post(sessions)).status()).toBe(405);
  const malformed = await page.request.delete(`${sessions}/${foreign.replaceAll("-", "")}`);
  expect(malformed.status()).toBe(404);
  expect(await malformed.json()).toEqual({ detail: "Not found" });

  await page.goto("/");
  await page.getByRole("button", { name: "Continue with Google" }).click();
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
  expect(denied.headers()["cache-control"]).toBe("no-store");
});
