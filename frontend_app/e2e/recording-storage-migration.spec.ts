import { expect, test } from "@playwright/test";

test.beforeEach(async ({ context, page }) => {
  await context.route("**/__storage-harness", (route) => route.fulfill({
    contentType: "text/html", body: "<!doctype html><html><body>Recording storage acceptance</body></html>",
  }));
  await page.goto("/__storage-harness");
});

test("recovers legacy audio and metadata without a previous owner, then never resurrects it", async ({ page }) => {
  const result = await page.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    const hints = { attendees: "Jane Smith, EHCP" };
    await h.seed("SonicBriefDrafts", "recordings", [{ ...h.draft(), preSessionData: hints }]);
    const queued = h.queued();
    await h.seed("SonicBriefUploadQueue", "pending-uploads", [{ ...queued, metadata: { ...queued.metadata, preSessionData: hints } }]);
    h.signIn("account-a");
    const [draft] = await h.getAllDrafts();
    const upload = await h.getQueuedRecording("old-upload");
    const recovered = {
      draftAudio: await draft.audioBlob.text(), continuation: await draft.continuationBlob.text(),
      consent: draft.recordingConsent, uploadAudio: await upload.blob.text(),
      status: upload.status, retryCount: upload.retryCount,
      draftHints: draft.preSessionData, uploadHints: upload.metadata.preSessionData,
      legacyDrafts: (await h.rows("SonicBriefDrafts", "recordings")).length,
      legacyQueue: (await h.rows("SonicBriefUploadQueue", "pending-uploads")).length,
    };
    await h.deleteDraftRecording("old-draft");
    await h.markRecordingUploaded("old-upload");
    return recovered;
  });
  expect(result).toEqual({
    draftAudio: "legacy audio", continuation: "continued audio", uploadAudio: "queued audio",
    consent: { accepted: true, policy_version: "recording-disclaimer-v1", accepted_at: "2026-10-28T10:00:00Z" },
    status: "failed", retryCount: 2, legacyDrafts: 0, legacyQueue: 0,
    draftHints: { attendees: "Jane Smith, EHCP" },
    uploadHints: { attendees: "Jane Smith, EHCP" },
  });
  await page.reload();
  expect(await page.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    return { drafts: (await h.getAllDrafts()).length, queue: await h.getQueuedCount() };
  })).toEqual({ drafts: 0, queue: 0 });
});

test("new devices do not get empty legacy databases", async ({ page }) => {
  const names = await page.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    h.signIn("account-a");
    await h.getAllDrafts();
    await h.getQueuedCount();
    return (await indexedDB.databases()).map((db) => db.name).sort();
  });
  expect(names).toEqual(["SonicBriefDrafts:account-a", "SonicBriefUploadQueue:account-a"]);
});

test("a retry preserves an existing scoped recording with the same ID", async ({ page }) => {
  expect(await page.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    h.signIn("account-a");
    // Create the scoped schema through the production reader first.
    await h.getAllDrafts();
    await h.seed("SonicBriefDrafts:account-a", "recordings", [{ ...h.draft(), duration: 99 }]);
    await h.seed("SonicBriefDrafts", "recordings", [h.draft()]);
    const [draft] = await h.getAllDrafts();
    return { duration: draft.duration, count: (await h.getAllDrafts()).length };
  })).toEqual({ duration: 99, count: 1 });
});

test("an aborted copy retains source audio and retries without partial writes", async ({ page }) => {
  expect(await page.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    h.signIn("account-a");
    await h.getAllDrafts();
    await h.seed("SonicBriefDrafts", "recordings", [h.draft("first"), h.draft("second")]);
    const original = IDBObjectStore.prototype.add;
    let writes = 0;
    IDBObjectStore.prototype.add = function (...args) {
      if (this.transaction.db.name === "SonicBriefDrafts:account-a" && ++writes === 2) {
        this.transaction.abort();
        throw new DOMException("Simulated full storage", "QuotaExceededError");
      }
      return original.apply(this, args);
    };
    try { await h.getAllDrafts(); }
    finally { IDBObjectStore.prototype.add = original; }
    const retained = (await h.rows("SonicBriefDrafts", "recordings")).length;
    const partial = (await h.rows("SonicBriefDrafts:account-a", "recordings")).length;
    return { retained, partial, recovered: (await h.getAllDrafts()).length };
  })).toEqual({ retained: 2, partial: 0, recovered: 2 });
});

test("concurrent tabs migrate each recording once", async ({ context, page }) => {
  await page.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    h.signIn("account-a");
    await h.seed("SonicBriefDrafts", "recordings", [h.draft()]);
  });
  const second = await context.newPage();
  await second.goto("/__storage-harness");
  const counts = await Promise.all([page, second].map((tab) => tab.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    return (await h.getAllDrafts()).length;
  })));
  expect(counts).toEqual([1, 1]);
});

test("another account cannot claim recordings after the transfer", async ({ page }) => {
  expect(await page.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    await h.seed("SonicBriefUploadQueue", "pending-uploads", [h.queued()]);
    h.signIn("account-a");
    const first = await h.getQueuedCount();
    h.signIn("account-b");
    const other = await h.getQueuedCount();
    h.signIn("account-a");
    return { first, other, restored: await h.getQueuedCount() };
  })).toEqual({ first: 1, other: 0, restored: 1 });
});

test("signing out leaves legacy recordings untouched", async ({ page }) => {
  expect(await page.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    await h.seed("SonicBriefUploadQueue", "pending-uploads", [h.queued()]);
    let rejected = false;
    try { await h.getQueuedCount(); } catch { rejected = true; }
    return { rejected, retained: (await h.rows("SonicBriefUploadQueue", "pending-uploads")).length };
  })).toEqual({ rejected: true, retained: 1 });
});

test("an account change during migration leaves the source available", async ({ page }) => {
  expect(await page.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    h.signIn("account-a");
    await h.seed("SonicBriefUploadQueue", "pending-uploads", [h.queued()]);
    const original = IDBObjectStore.prototype.getAll;
    IDBObjectStore.prototype.getAll = function (...args) {
      const request = original.apply(this, args);
      if (this.transaction.db.name === "SonicBriefUploadQueue") {
        request.addEventListener("success", () => h.signIn("account-b"), { once: true });
      }
      return request;
    };
    let rejected = false;
    try { await h.getQueuedCount(); } catch { rejected = true; }
    finally { IDBObjectStore.prototype.getAll = original; }
    return {
      rejected,
      retained: (await h.rows("SonicBriefUploadQueue", "pending-uploads")).length,
      copied: (await h.rows("SonicBriefUploadQueue:account-a", "pending-uploads")).length,
    };
  })).toEqual({ rejected: true, retained: 1, copied: 0 });
});

test("an old open tab blocks migration without deleting its recordings", async ({ page }) => {
  expect(await page.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    h.signIn("account-a");
    await h.seed("SonicBriefUploadQueue", "pending-uploads", [h.queued()]);
    const old = await new Promise<IDBDatabase>((resolve) => {
      const request = indexedDB.open("SonicBriefUploadQueue", 1);
      request.onsuccess = () => resolve(request.result);
    });
    let message = "";
    try { await h.getQueuedCount(); } catch (error) { message = String(error); }
    old.close();
    return { blocked: message.includes("Close other Sonic Brief tabs"), recovered: await h.getQueuedCount() };
  })).toEqual({ blocked: true, recovered: 1 });
});

test("an interrupted transfer stays with its first account after the copy commits", async ({ page }) => {
  expect(await page.evaluate(async () => {
    const path = "/e2e/harness/recording-storage.ts";
    const h = await import(path);
    h.signIn("account-a");
    await h.seed("SonicBriefUploadQueue", "pending-uploads", [h.queued()]);
    const original = IDBDatabase.prototype.transaction;
    IDBDatabase.prototype.transaction = function (...args) {
      const transaction = original.apply(this, args);
      if (this.name === "SonicBriefUploadQueue:account-a" && args[1] === "readwrite") {
        transaction.addEventListener("complete", () => h.signIn("account-b"), { once: true });
      }
      return transaction;
    };
    let interrupted = false;
    try { await h.getQueuedCount(); } catch { interrupted = true; }
    finally { IDBDatabase.prototype.transaction = original; }
    let otherAccountBlocked = false;
    try { await h.getQueuedCount(); }
    catch (error) { otherAccountBlocked = String(error).includes("account that started recovering"); }
    const retained = (await h.rows("SonicBriefUploadQueue", "pending-uploads")).length;
    h.signIn("account-a");
    return { interrupted, otherAccountBlocked, retained, recovered: await h.getQueuedCount(),
      cleared: (await h.rows("SonicBriefUploadQueue", "pending-uploads")).length };
  })).toEqual({ interrupted: true, otherAccountBlocked: true, retained: 1, recovered: 1, cleared: 0 });
});
