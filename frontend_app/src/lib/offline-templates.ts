import { openDB, readOfflineTemplates, scopeOf, session } from "./offline-template-store";
import type { AuthSessionUser } from "@/shared/session/data/types";
import type { OfflineTemplates } from "./offline-template-store";

let pending: { scope: string; promise: Promise<OfflineTemplates> } | null = null;
const isBrowserOnline = (): boolean => navigator.onLine;

export function prepareOfflineTemplates(user: AuthSessionUser): Promise<OfflineTemplates> {
  const scope = scopeOf(user);
  if (pending?.scope === scope) return pending.promise;
  const promise = (async () => {
    if (!isBrowserOnline()) return readOfflineTemplates();
    const { listAllFolders, listAllTemplates } = await import("@/shared/data/templates");
    // The list endpoint returns complete templates, including talking points and consent text.
    // Reuse those records instead of requesting every subcategory again by ID.
    const [folders, templates] = await Promise.all([listAllFolders("runtime"), listAllTemplates("runtime")]);
    if (!isBrowserOnline()) throw new Error("Connection lost during offline preparation. Retry when online.");
    const snapshot = { scope, savedAt: Date.now(), folders, templates };
    if (!session() || scopeOf(session()!.user) !== scope) throw new Error("Account changed during offline preparation.");
    const db = await openDB();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction("catalogue", "readwrite");
      tx.objectStore("catalogue").put(snapshot);
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onabort = () => { db.close(); reject(tx.error); };
    });
    return snapshot;
  })();
  pending = { scope, promise };
  void promise.finally(() => { if (pending?.promise === promise) pending = null; }).catch(() => {});
  return promise;
}
