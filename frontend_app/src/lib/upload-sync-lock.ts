import { openDB } from 'idb';
import { getRememberedUser } from './offline-template-store';

const LEASE_MS = 120_000;
const RENEW_MS = 15_000;
const STORE = 'leases';

export interface UploadSyncLock {
  owner: string;
  signal: AbortSignal;
  assertOwned: () => Promise<void>;
}

/**
 * One uploader per account across tabs, with a renewable lease for browsers without Web Locks.
 * This fences client ownership; server idempotency is still needed for an accepted request whose response is lost.
 */
export async function withUploadSyncLock<T>(
  accountId: string,
  work: (lock: UploadSyncLock) => Promise<T>,
): Promise<T | null> {
  const controller = new AbortController();
  const abort = () => controller.abort();
  window.addEventListener('sonic:auth-session-cleared', abort);
  window.addEventListener('pagehide', abort);
  const run = async () => {
    const db = await openDB('SonicBriefUploadSyncLocks', 1, {
      upgrade(database) { database.createObjectStore(STORE); },
    });
    const owner = crypto.randomUUID();
    const accountChanged = () => getRememberedUser()?.user_id !== accountId;
    const lost = () => {
      controller.abort();
      return new DOMException('Upload ownership ended. The recording remains saved.', 'AbortError');
    };
    const transactLease = async (acquire: boolean): Promise<boolean> => {
      const tx = db.transaction(STORE, 'readwrite');
      const current = await tx.store.get(accountId);
      const now = Date.now();
      const owned = !accountChanged() && !controller.signal.aborted &&
        (acquire ? !current || current.expiresAt <= now : current?.owner === owner && current.expiresAt > now);
      if (owned) await tx.store.put({ owner, expiresAt: now + LEASE_MS }, accountId);
      await tx.done;
      return owned;
    };
    if (!(await transactLease(true))) { db.close(); return null; }

    const assertOwned = async () => {
      try { if (!(await transactLease(false))) throw lost(); }
      catch (error) { controller.abort(); throw error; }
    };
    const timer = setInterval(() => { void assertOwned().catch(() => {}); }, RENEW_MS);
    try {
      await assertOwned();
      return await work({ owner, signal: controller.signal, assertOwned });
    } finally {
      clearInterval(timer);
      controller.abort();
      try {
        const tx = db.transaction(STORE, 'readwrite');
        if ((await tx.store.get(accountId))?.owner === owner) await tx.store.delete(accountId);
        await tx.done;
      } finally { db.close(); }
    }
  };
  try {
    const locks = typeof navigator === 'undefined' ? undefined : (navigator as Partial<Navigator>).locks;
    if (locks) {
      return await locks.request(`sonic-upload-sync:${encodeURIComponent(accountId)}`,
        { mode: 'exclusive', ifAvailable: true }, lock => lock ? run() : null);
    }
    return await run();
  } finally {
    controller.abort();
    window.removeEventListener('sonic:auth-session-cleared', abort);
    window.removeEventListener('pagehide', abort);
  }
}
