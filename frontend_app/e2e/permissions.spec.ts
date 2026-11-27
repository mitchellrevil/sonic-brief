import { expect, test } from './fixtures';
import { storageStatePath } from './utils/config';
import { ensureBusinessUnitAssigned } from './utils/onboarding';
import type { Page } from "@playwright/test";

async function simulateLegacyEditorSession(page: Page) {
  await page.route("**/api/v1/auth/me", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    for (const user of [body, body?.data, body?.user, body?.data?.user]) {
      if (user && typeof user === "object") {
        delete user.editor_usage_agreement_accepted;
        delete user.editor_usage_agreement_accepted_at;
      }
    }
    await route.fulfill({ response, body: JSON.stringify(body) });
  });
}

test.describe('user role', () => {
  test.use({ storageState: storageStatePath('user') });

  test('can access upload flow', async ({ page }) => {
    await page.goto('/simple-upload');
    await expect(page).toHaveURL(/\/simple-upload/);
    await ensureBusinessUnitAssigned(page, { preferredName: 'Childrens Services' });
    await expect(page.getByRole('heading', { name: /New Recording/i })).toBeVisible({ timeout: 15_000 });
  });

  test('legacy editor can record without accepting the agreement; the gate is on Templates only', async ({ page }) => {
    await simulateLegacyEditorSession(page);
    await page.goto('/simple-upload');
    await ensureBusinessUnitAssigned(page, { preferredName: 'Childrens Services' });

    await expect(page.getByRole('heading', { name: /New Recording/i })).toBeVisible({ timeout: 15_000 });
    await expect(page.getByRole('dialog', { name: 'Editor Usage Agreement' })).toHaveCount(0);

    await page.goto('/prompt-management');
    await expect(page.getByRole('dialog', { name: 'Editor Usage Agreement' })).toBeVisible();
  });

  test('legacy editor can reopen Record & upload offline without the agreement field', async ({ page, context }) => {
    await simulateLegacyEditorSession(page);
    await page.goto('/simple-upload');
    await ensureBusinessUnitAssigned(page, { preferredName: 'Childrens Services' });
    await expect(page.getByRole('heading', { name: /New Recording/i })).toBeVisible({ timeout: 15_000 });
    await page.evaluate(async () => {
      await navigator.serviceWorker.ready;
      const raw = localStorage.getItem("sonic-offline-session-v1");
      if (!raw) throw new Error("Expected the online session to be cached for offline use.");
      const cached = JSON.parse(raw);
      delete cached.user.editor_usage_agreement_accepted;
      delete cached.user.editor_usage_agreement_accepted_at;
      localStorage.setItem("sonic-offline-session-v1", JSON.stringify(cached));
    });

    await context.setOffline(true);
    await page.reload();

    await expect(page.getByRole('heading', { name: /New Recording/i })).toBeVisible({ timeout: 15_000 });
    await expect(page.getByRole('dialog', { name: 'Editor Usage Agreement' })).toHaveCount(0);
  });

  test('cannot access admin pages', async ({ page }) => {
    await page.goto('/admin/user-management');
    await ensureBusinessUnitAssigned(page, { preferredName: 'Childrens Services' });
    await expect(page).toHaveURL(/\/unauthorised/);
    await expect(page.getByRole('heading', { name: 'Unauthorized' })).toBeVisible();
  });
});

test.describe('editor role', () => {
  test.use({ storageState: storageStatePath('editor') });

  test('can access upload flow', async ({ page }) => {
    await page.goto('/simple-upload');
    await expect(page).toHaveURL(/\/simple-upload/);
    await ensureBusinessUnitAssigned(page, { preferredName: 'Childrens Services' });
    await expect(page.getByRole('heading', { name: /New Recording/i })).toBeVisible({ timeout: 15_000 });
  });

  test('cannot access admin pages', async ({ page }) => {
    await page.goto('/admin/user-management');
    await ensureBusinessUnitAssigned(page, { preferredName: 'Childrens Services' });
    await expect(page).toHaveURL(/\/unauthorised/);
    await expect(page.getByRole('heading', { name: 'Unauthorized' })).toBeVisible();
  });
});

test.describe('admin role', () => {
  test.use({ storageState: storageStatePath('admin') });

  test('can access upload flow', async ({ page }) => {
    await page.goto('/simple-upload');
    await expect(page).toHaveURL(/\/simple-upload/);
    await ensureBusinessUnitAssigned(page, { preferredName: 'Childrens Services' });
    await expect(page.getByRole('heading', { name: /New Recording/i })).toBeVisible({ timeout: 15_000 });
  });
});
