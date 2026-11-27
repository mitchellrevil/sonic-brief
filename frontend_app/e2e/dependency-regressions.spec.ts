import { expect, test } from "@playwright/test";

test.describe.configure({ timeout: 60_000 });

test.beforeEach(async ({ request }) => {
  const reset = await request.post("http://127.0.0.1:8111/__test/reset");
  expect(reset.ok()).toBe(true);
});

test("credential sign-in loads the real API session, survives reload, and signs out", async ({ page }) => {
  const errors: Array<string> = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "Alternative: Sign in with credentials" }).click();
  await page.getByLabel("Username").fill("regression@example.com");
  await page.getByLabel("Password", { exact: true }).fill("Local-test-password-123!");
  const session = page.waitForResponse((r) => r.url().endsWith("/api/v1/auth/me") && r.status() === 200);
  await page.getByRole("button", { name: "Sign In with Credentials", exact: true }).click();
  expect((await (await session).json()).data.email).toBe("regression@example.com");
  await expect(page).toHaveURL(/\/simple-upload/);
  const restored = page.waitForResponse((r) => r.url().endsWith("/api/v1/auth/me") && r.status() === 200);
  await page.reload({ waitUntil: "domcontentloaded" });
  await restored;
  await expect(page).toHaveURL(/\/simple-upload/);
  await page.getByRole("button", { name: "Logout", exact: true }).click();
  await expect(page).toHaveURL(/\/login/);
  await page.goto("/simple-upload", { waitUntil: "domcontentloaded" });
  await expect(page).toHaveURL(/\/login/);
  expect(errors).toEqual([]);
});

test("anonymous protected-page visits return to sign-in without a server error", async ({ page }) => {
  const statuses: Array<number> = [];
  page.on("response", (response) => {
    if (response.url().includes("/api/v1/auth/me")) statuses.push(response.status());
  });
  await page.goto("/audio-recordings", { waitUntil: "domcontentloaded" });
  await expect(page).toHaveURL(/\/login/);
  await expect(page.getByText("Welcome Back", { exact: true })).toBeVisible();
  expect(statuses).toContain(401);
  expect(statuses.some((status) => status >= 500)).toBe(false);
});
