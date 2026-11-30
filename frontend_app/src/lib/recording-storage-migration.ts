import { wrap } from "idb";
import { recordingDatabaseName } from "./recording-storage-scope";

const MIGRATION_STORE = "recording-migration";

// TODO(AB#44933): Remove this migration and both call sites after the production
// transition is complete and legacy device recordings have been recovered.
// Legacy recordings had no owner; retain that behaviour by transferring them
// once to the signed-in account. All new recordings remain account-scoped.
export async function migrateLegacyRecordings(
  legacyName: string,
  storeName: string,
  destination: IDBDatabase,
): Promise<void> {
  const checkAccount = () => {
    if (recordingDatabaseName(legacyName) !== destination.name) {
      throw new Error("The signed-in account changed while recovering recordings.");
    }
  };

  const locks = (navigator as Partial<Navigator>).locks;
  if (!locks) {
    // Scoped recording storage still works without Web Locks. Recovering unowned
    // legacy audio needs the cross-account lock; never copy or clear it unlocked.
    let noLegacyDatabase = false;
    try {
      noLegacyDatabase = !(await indexedDB.databases()).some(database => database.name === legacyName);
    } catch { /* Older browsers may not support safe database discovery. */ }
    checkAccount();
    if (noLegacyDatabase) return;
    throw new Error('Use an up-to-date browser to recover older saved recordings. Your recordings remain on this device.');
  }

  // Serialise the entire copy/delete sequence across tabs and accounts.
  await locks.request(`sonic-recording-migration:${legacyName}`, async () => {
    checkAccount();
    const source = await openLegacyDatabase(legacyName);
    if (!source) return;

    const legacy = wrap(source);
    try {
      if (!legacy.objectStoreNames.contains(storeName)) return;
      // Remember ownership in the source database before copying. If a tab
      // closes after the copy commits, another account cannot claim the source
      // that is still waiting to be cleared.
      const sourceTransaction = legacy.transaction([storeName, MIGRATION_STORE], "readwrite");
      const committedSource = sourceTransaction.done;
      void committedSource.catch(() => {});
      const ownership = sourceTransaction.objectStore(MIGRATION_STORE);
      const owner = await ownership.get(storeName) as string | undefined;
      const recordings = await sourceTransaction.objectStore(storeName).getAll() as Array<{ id: IDBValidKey }>;
      if (!recordings.length) {
        await committedSource;
        return;
      }
      if (owner && owner !== destination.name) {
        sourceTransaction.abort();
        await committedSource.catch(() => {});
        throw new Error("Sign in with the account that started recovering saved recordings.");
      }
      await ownership.put(destination.name, storeName);
      await committedSource;
      checkAccount();

      const transaction = wrap(destination).transaction(storeName, "readwrite");
      // Observe aborts even if an individual request rejects first.
      const committed = transaction.done;
      void committed.catch(() => {});
      try {
        for (const recording of recordings) {
          // A retry must never overwrite a newer scoped record with old data.
          if (await transaction.store.getKey(recording.id) === undefined) {
            await transaction.store.add(recording);
          }
        }
        await committed;
      } catch (error) {
        try { transaction.abort(); } catch { /* Already aborted by IndexedDB. */ }
        await committed.catch(() => {});
        throw error;
      }
      checkAccount();
      // Never remove source audio until every destination write has committed.
      await legacy.clear(storeName);
    } finally {
      legacy.close();
    }
  });
  checkAccount();
}

function openLegacyDatabase(name: string): Promise<IDBDatabase | undefined> {
  return new Promise((resolve, reject) => {
    // The old app opens version 1. Advancing the legacy database stops an old
    // tab writing more recordings between our snapshot and source cleanup.
    const request = indexedDB.open(name, 2);
    let missing = false;
    let blocked = false;
    request.onupgradeneeded = (event) => {
      missing = event.oldVersion === 0;
      // Do not create empty legacy databases on devices with no old recordings.
      if (missing || blocked) request.transaction?.abort();
      else request.result.createObjectStore(MIGRATION_STORE);
    };
    request.onblocked = () => {
      blocked = true;
      reject(new Error("Close other Sonic Brief tabs, then retry recovering saved recordings."));
    };
    request.onerror = () => {
      if (missing) resolve(undefined);
      else reject(request.error);
    };
    request.onsuccess = () => {
      if (blocked) request.result.close();
      else resolve(request.result);
    };
  });
}
