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
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL("/");
  expect((await page.request.get("/api/auth/me")).status()).toBe(401);
});

test("invalid callback stays on the trusted app and shows an error", async ({ page }) => {
  await page.goto("/api/auth/google/callback?state=bad&next=https://evil.test");
  await expect(page).toHaveURL("/?auth=invalid");
  await expect(page.getByRole("alert").filter({ hasText: "invalid or expired" })).toBeVisible();
  expect((await page.request.get("/api/auth/google/profile")).status()).toBe(404);
});
