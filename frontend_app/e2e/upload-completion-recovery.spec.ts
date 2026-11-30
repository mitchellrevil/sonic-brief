import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

const source = 'https://storage.example.com/recordings/account-a/source.wav';

test.beforeEach(async ({ context, page }) => {
  await context.route('**/__upload-completion', route => route.fulfill({ contentType: 'text/html', body: '<html><body>Completion recovery</body></html>' }));
  await context.route('**/health/ready', route => route.fulfill({ contentType: 'application/json', body: '{}' }));
  await page.goto('/__upload-completion');
  await page.evaluate(async () => {
    const harnessPath = '/e2e/harness/recording-storage.ts';
    (await import(harnessPath)).signIn('account-a');
  });
});

async function saveReceipt(page: Page) {
  return page.evaluate(async (blobUrl) => {
    const queuePath = '/src/lib/pwa-queue.ts';
    const queue = await import(queuePath);
    const id = await queue.queueRecording(new Blob(['original audio'], { type: 'audio/wav' }), {
      categoryId: 'folder', subcategoryId: 'template', timestamp: Date.now(), fileName: 'source.wav',
    });
    await queue.markRecordingUploading(id, { accountId: 'account-a', owner: 'previous-tab' });
    await queue.setRecordingCompletionReceipt(id, { actionId: '11111111-1111-4111-8111-111111111111', payload: {
      blob_url: blobUrl, filename: 'source.wav', prompt_category_id: 'folder', prompt_subcategory_id: 'template',
      recording_consent: { accepted: true, accepted_at: '2026-11-05T14:00:00Z', policy_version: 'test' },
    } }, { accountId: 'account-a', owner: 'previous-tab' });
    return id;
  }, source);
}

test('recovers the same accepted job from IndexedDB after a lost response and page restart', async ({ context, page }) => {
  const requests: Array<unknown> = [];
  let tokens = 0;
  await context.route('**/upload/request-token', route => { tokens++; return route.fulfill({ status: 500, body: 'Unexpected new source' }); });
  await context.route('**/upload/complete', async route => {
    requests.push(route.request().postDataJSON());
    if (requests.length === 1) await route.abort('failed');
    else await route.fulfill({ contentType: 'application/json', body: JSON.stringify({ id: 'original-accepted-job', status: 'uploaded' }) });
  });
  const id = await saveReceipt(page);
  const first = await page.evaluate(async (queueId) => {
    const queuePath = '/src/lib/pwa-queue.ts';
    const completePath = '/src/features/recordings/data/upload-completion.ts';
    const queue = await import(queuePath);
    const receipt = (await queue.getQueuedRecording(queueId)).completionReceipt;
    try { await (await import(completePath)).completeUploadedFile(receipt); return 'unexpected'; }
    catch { return 'response-lost'; }
  }, id);
  expect(first).toBe('response-lost');

  await page.reload();
  const result = await page.evaluate(async () => {
    const path = '/src/features/recordings/data/sync-service.ts';
    return (await import(path)).startSync();
  });
  expect(result).toMatchObject({ success: 1, failed: 0 });
  expect(requests).toHaveLength(2);
  expect(requests[1]).toEqual(requests[0]);
  expect(tokens).toBe(0);
  expect(JSON.stringify(requests)).not.toContain('sig=');
  expect(await page.evaluate(async (queueId) => {
    const path = '/src/lib/pwa-queue.ts';
    return (await import(path)).getQueuedRecording(queueId);
  }, id)).toBeUndefined();
});

test('missing earlier source retains its receipt and audio without another upload', async ({ context, page }) => {
  let tokens = 0;
  await context.route('**/upload/request-token', route => { tokens++; return route.fulfill({ status: 500 }); });
  await context.route('**/upload/complete', route => route.fulfill({
    status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RES_001', message: 'Earlier source is unavailable' } }),
  }));
  const id = await saveReceipt(page);
  await page.reload();
  const result = await page.evaluate(async (queueId) => {
    const servicePath = '/src/features/recordings/data/sync-service.ts';
    const queuePath = '/src/lib/pwa-queue.ts';
    const outcome = await (await import(servicePath)).startSync();
    const row = await (await import(queuePath)).getQueuedRecording(queueId);
    return { outcome, blobSize: row.blob.size, source: row.completionReceipt.payload.blob_url, error: row.error };
  }, id);
  expect(result.outcome).toMatchObject({ success: 0, failed: 1 });
  expect(result.blobSize).toBe(14);
  expect(result.source).toBe(source);
  expect(result.error).toContain('Unable to confirm the earlier upload');
  expect(tokens).toBe(0);
});

test('a different signed-in account cannot see or replay the saved receipt', async ({ context, page }) => {
  let completions = 0;
  await context.route('**/upload/complete', route => { completions++; return route.fulfill({ status: 500 }); });
  const id = await saveReceipt(page);
  const result = await page.evaluate(async (queueId) => {
    const harnessPath = '/e2e/harness/recording-storage.ts';
    (await import(harnessPath)).signIn('account-b');
    window.dispatchEvent(new Event('sonic:auth-session-cleared'));
    const servicePath = '/src/features/recordings/data/sync-service.ts';
    const queuePath = '/src/lib/pwa-queue.ts';
    const outcome = await (await import(servicePath)).startSync();
    const visible = await (await import(queuePath)).getQueuedRecording(queueId);
    return { outcome, visible };
  }, id);
  expect(result).toMatchObject({ outcome: { total: 0 }, visible: undefined });
  expect(completions).toBe(0);
});
