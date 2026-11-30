import { expect, test } from '@playwright/test';
import type { UploadSyncLock } from '../src/lib/upload-sync-lock';

test.beforeEach(async ({ context, page }) => {
  await context.route('**/__upload-lock', route => route.fulfill({ contentType: 'text/html', body: '<html><body>Upload lock tests</body></html>' }));
  await page.goto('/__upload-lock');
  await page.evaluate(async () => {
    const path = '/e2e/harness/recording-storage.ts';
    const h = await import(path);
    h.signIn('account-a');
  });
});

for (const fallback of [false, true]) {
  test(`serialises two tabs using ${fallback ? 'IndexedDB fallback' : 'Web Locks'}`, async ({ context, page }) => {
    const second = await context.newPage();
    await second.goto('/__upload-lock');
    for (const tab of [page, second]) {
      await tab.evaluate(async (disableWebLocks) => {
        if (disableWebLocks) Object.defineProperty(navigator, 'locks', { value: undefined });
        const path = '/src/lib/upload-sync-lock.ts';
        (window as any).withLock = (await import(path)).withUploadSyncLock;
      }, fallback);
    }
    await page.evaluate(() => {
      const w = window as any;
      w.running = w.withLock('account-a', async () => {
        w.entered = true;
        await new Promise(resolve => { w.release = resolve; });
        return 'first';
      });
    });
    await expect.poll(() => page.evaluate(() => (window as any).entered)).toBe(true);
    expect(await second.evaluate(() => (window as any).withLock('account-a', () => 'duplicate'))).toBeNull();
    await page.evaluate(() => (window as any).release());
    expect(await page.evaluate(() => (window as any).running)).toBe('first');
    expect(await second.evaluate(() => (window as any).withLock('account-a', () => 'next'))).toBe('next');
  });
}

test('expired fallback ownership can be reclaimed and the stale owner is fenced', async ({ context, page }) => {
  await page.evaluate(async () => {
    Object.defineProperty(navigator, 'locks', { value: undefined });
    const path = '/src/lib/upload-sync-lock.ts';
    const { withUploadSyncLock } = await import(path);
    const w = window as any;
    w.running = withUploadSyncLock('account-a', async (lock: UploadSyncLock) => {
      w.owner = lock;
      await new Promise(resolve => { w.release = resolve; });
      try { await lock.assertOwned(); return 'incorrect'; }
      catch { return lock.signal.aborted ? 'fenced' : 'incorrect'; }
    });
  });
  await expect.poll(() => page.evaluate(() => Boolean((window as any).owner))).toBe(true);
  // Expire the lease as if the original tab had stopped renewing it.
  await page.evaluate(async () => {
    const db = await new Promise<IDBDatabase>(resolve => { const r = indexedDB.open('SonicBriefUploadSyncLocks'); r.onsuccess = () => resolve(r.result); });
    await new Promise<void>(resolve => {
      const tx = db.transaction('leases', 'readwrite');
      tx.objectStore('leases').put({ owner: 'expired-owner', expiresAt: 0 }, 'account-a');
      tx.oncomplete = () => resolve();
    });
    db.close();
  });
  const second = await context.newPage();
  await second.goto('/__upload-lock');
  expect(await second.evaluate(async () => {
    Object.defineProperty(navigator, 'locks', { value: undefined });
    const path = '/src/lib/upload-sync-lock.ts';
    return (await import(path)).withUploadSyncLock('account-a', () => 'recovered');
  })).toBe('recovered');
  await page.evaluate(() => (window as any).release());
  expect(await page.evaluate(() => (window as any).running)).toBe('fenced');
});

test('account changes release only the original attempt and stale completions cannot delete a new claim', async ({ page }) => {
  const result = await page.evaluate(async () => {
    const harnessPath = '/e2e/harness/recording-storage.ts';
    const h = await import(harnessPath);
    const path = '/src/lib/pwa-queue.ts';
    const q = await import(path);
    const id = await q.queueRecording(new Blob(['audio'], { type: 'audio/wav' }), { categoryId: 'folder', subcategoryId: 'template', timestamp: 1 });
    const original = { accountId: 'account-a', owner: 'first' };
    await q.markRecordingUploading(id, original);
    const visibleWithoutRecovery = (await q.getPendingRecordings()).length;
    const recoverable = (await q.getPendingRecordings(true, 'account-a')).length;
    h.signIn('account-b');
    await q.releaseRecordingUpload(id, original);
    const oldRows = await h.rows('SonicBriefUploadQueue:account-a', 'pending-uploads');
    const newId = await q.queueRecording(new Blob(['other']), { categoryId: 'folder', subcategoryId: 'template', timestamp: 2 });
    await q.markRecordingUploading(id, { accountId: 'account-a', owner: 'second' });
    // A suspended tab resumes after its last lease check with its original pending snapshot.
    // Its stale claim and finally cleanup must both leave the newer owner intact.
    await q.markRecordingUploading(id, original);
    await q.releaseRecordingUpload(id, original);
    await q.markRecordingUploaded(id, original);
    await q.markRecordingFailed(id, 'stale error', original);
    const finalRows = await h.rows('SonicBriefUploadQueue:account-a', 'pending-uploads');
    return { visibleWithoutRecovery, recoverable, released: oldRows[0].status, finalStatus: finalRows[0].status, owner: finalRows[0].uploadOwner, otherRetained: Boolean(await q.getQueuedRecording(newId)) };
  });
  expect(result).toEqual({ visibleWithoutRecovery: 0, recoverable: 1, released: 'pending', finalStatus: 'uploading', owner: 'second', otherRetained: true });
});

test('a session clear before lease acquisition prevents an old attempt even after the same account returns', async ({ page }) => {
  const result = await page.evaluate(async () => {
    Object.defineProperty(navigator, 'locks', { value: undefined });
    const path = '/src/lib/upload-sync-lock.ts';
    const { withUploadSyncLock } = await import(path);
    let entered = false;
    const running = withUploadSyncLock('account-a', async () => { entered = true; return 'incorrect'; });
    window.dispatchEvent(new Event('sonic:auth-session-cleared'));
    // The account ID is unchanged, as with signing out and back into the same account.
    return { result: await running, entered };
  });
  expect(result).toEqual({ result: null, entered: false });
});

test('a tab paused between lease check and claim cannot overwrite a replacement uploader', async ({ context, page }) => {
  await page.evaluate(async () => {
    Object.defineProperty(navigator, 'locks', { value: undefined });
    const queuePath = '/src/lib/pwa-queue.ts';
    const lockPath = '/src/lib/upload-sync-lock.ts';
    const q = await import(queuePath);
    const { withUploadSyncLock } = await import(lockPath);
    const id = await q.queueRecording(new Blob(['audio']), { categoryId: 'folder', subcategoryId: 'template', timestamp: 1 });
    const w = window as any;
    w.running = withUploadSyncLock('account-a', async (lock: UploadSyncLock) => {
      const [snapshot] = await q.getPendingRecordings(true, 'account-a');
      await lock.assertOwned();
      w.paused = true;
      await new Promise(resolve => { w.resume = resolve; });
      const ownership = { accountId: 'account-a', owner: lock.owner };
      await q.markRecordingUploading(id, ownership, snapshot.uploadOwner);
      await q.releaseRecordingUpload(id, ownership);
      return (await q.getQueuedRecording(id))?.uploadOwner;
    });
  });
  await expect.poll(() => page.evaluate(() => (window as any).paused)).toBe(true);
  await page.evaluate(async () => {
    const db = await new Promise<IDBDatabase>(resolve => { const r = indexedDB.open('SonicBriefUploadSyncLocks'); r.onsuccess = () => resolve(r.result); });
    await new Promise<void>(resolve => {
      const tx = db.transaction('leases', 'readwrite');
      tx.objectStore('leases').put({ owner: 'expired', expiresAt: 0 }, 'account-a');
      tx.oncomplete = () => resolve();
    });
    db.close();
  });
  const second = await context.newPage();
  await second.goto('/__upload-lock');
  await second.evaluate(async () => {
    Object.defineProperty(navigator, 'locks', { value: undefined });
    const queuePath = '/src/lib/pwa-queue.ts';
    const lockPath = '/src/lib/upload-sync-lock.ts';
    const q = await import(queuePath);
    const w = window as any;
    w.running = (await import(lockPath)).withUploadSyncLock('account-a', async (lock: UploadSyncLock) => {
      const [snapshot] = await q.getPendingRecordings(true, 'account-a');
      await q.markRecordingUploading(snapshot.id, { accountId: 'account-a', owner: lock.owner }, snapshot.uploadOwner);
      w.owner = lock.owner;
      await new Promise(resolve => { w.release = resolve; });
    });
  });
  await expect.poll(() => second.evaluate(() => Boolean((window as any).owner))).toBe(true);
  const owner = await second.evaluate(() => (window as any).owner);
  await page.evaluate(() => (window as any).resume());
  expect(await page.evaluate(() => (window as any).running)).toBe(owner);
  await second.evaluate(() => (window as any).release());
  await second.evaluate(() => (window as any).running);
});

test('renews the fallback lease and aborts work when the session is cleared', async ({ page }) => {
  await page.clock.install();
  await page.evaluate(async () => {
    Object.defineProperty(navigator, 'locks', { value: undefined });
    const path = '/src/lib/upload-sync-lock.ts';
    const { withUploadSyncLock } = await import(path);
    const w = window as any;
    w.running = withUploadSyncLock('account-a', async (lock: UploadSyncLock) => {
      w.entered = true;
      await new Promise(resolve => lock.signal.addEventListener('abort', resolve, { once: true }));
      return 'aborted';
    });
    w.expiry = async () => {
      const db = await new Promise<IDBDatabase>(resolve => { const r = indexedDB.open('SonicBriefUploadSyncLocks'); r.onsuccess = () => resolve(r.result); });
      const expiry = await new Promise<number>(resolve => {
        const r = db.transaction('leases').objectStore('leases').get('account-a');
        r.onsuccess = () => resolve(r.result?.expiresAt ?? 0);
      });
      db.close();
      return expiry;
    };
  });
  await expect.poll(() => page.evaluate(() => Boolean((window as any).entered))).toBe(true);
  const original = await page.evaluate(() => (window as any).expiry());
  await page.clock.fastForward(15_000);
  await expect.poll(() => page.evaluate(() => (window as any).expiry())).toBeGreaterThan(original);
  await page.evaluate(() => window.dispatchEvent(new Event('sonic:auth-session-cleared')));
  expect(await page.evaluate(() => (window as any).running)).toBe('aborted');
  expect(await page.evaluate(() => (window as any).expiry())).toBe(0);
});

test('without Web Locks legacy recovery fails safely and preserves the original audio', async ({ page }) => {
  const result = await page.evaluate(async () => {
    const harnessPath = '/e2e/harness/recording-storage.ts';
    const h = await import(harnessPath);
    await h.seed('SonicBriefUploadQueue', 'pending-uploads', [h.queued()]);
    Object.defineProperty(navigator, 'locks', { value: undefined });
    let message = '';
    try { await h.getQueuedCount(); }
    catch (error) { message = (error as Error).message; }
    const [original] = await h.rows('SonicBriefUploadQueue', 'pending-uploads');
    return { message, audio: await original.blob.text(), status: original.status };
  });
  expect(result).toEqual({
    message: 'Use an up-to-date browser to recover older saved recordings. Your recordings remain on this device.',
    audio: 'queued audio', status: 'failed',
  });
});
