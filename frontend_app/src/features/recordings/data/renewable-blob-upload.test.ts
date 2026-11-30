import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { uploadWithRenewal } from "./renewable-blob-upload";

const mocks = vi.hoisted(() => ({ stage: vi.fn(), commit: vi.fn(), upload: vi.fn() }));
vi.mock("@azure/storage-blob", () => ({
  BlockBlobClient: class {
    constructor(readonly url: string) {}
    stageBlock(...args: Array<unknown>) { return mocks.stage(this.url, ...args); }
    commitBlockList(...args: Array<unknown>) { return mocks.commit(this.url, ...args); }
    uploadData = mocks.upload;
  },
}));
const start = new Date("2026-11-05T12:00:00Z").getTime();
const authorisation = (minutes: number, token = "initial") => ({
  blob_url: "https://storage/recordings/clip.wav",
  sas_url: `https://storage/recordings/clip.wav?sig=${token}`,
  expiry: new Date(start + minutes * 60_000).toISOString(),
  upload_grant: "signed-grant",
});
const file = (blocks: number) => new File([new Uint8Array(blocks * 4 * 1024 * 1024)], "clip.wav", { type: "audio/wav" });

describe("bounded blob authorisation renewal", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(start);
    vi.clearAllMocks();
    mocks.stage.mockResolvedValue({});
    mocks.commit.mockResolvedValue({});
  });
  afterEach(() => vi.useRealTimers());

  it("finishes a transfer beyond one hour, retaining all staged block IDs", async () => {
    let transferred = 0;
    mocks.stage.mockImplementation(async () => {
      transferred++;
      if (transferred === 4) vi.setSystemTime(start + 62 * 60_000);
    });
    const renew = vi.fn().mockResolvedValue(authorisation(122, "renewed"));
    const progress = vi.fn();
    await uploadWithRenewal(file(5), authorisation(60), renew, { onClient: vi.fn(), onProgress: progress });
    expect(renew).toHaveBeenCalledOnce();
    expect(mocks.stage).toHaveBeenCalledTimes(5);
    const staged = mocks.stage.mock.calls.map((call) => call[1]);
    expect(new Set(staged).size).toBe(5);
    expect(mocks.commit.mock.calls[0][0]).toContain("sig=renewed");
    expect(mocks.commit.mock.calls[0][1]).toEqual(staged);
    expect(progress.mock.calls.at(-1)?.[0]).toBe(5 * 4 * 1024 * 1024);
  });

  it("retries the same block once when authorisation expires in flight", async () => {
    mocks.stage.mockImplementationOnce(async () => {
      vi.setSystemTime(start + 61 * 60_000);
      throw { statusCode: 403, code: "AuthenticationFailed" };
    });
    const renew = vi.fn().mockResolvedValue(authorisation(121, "renewed"));
    await uploadWithRenewal(file(1), authorisation(60), renew, { onClient: vi.fn() });
    expect(renew).toHaveBeenCalledOnce();
    expect(mocks.stage.mock.calls[0][1]).toBe(mocks.stage.mock.calls[1][1]);
    expect(mocks.stage.mock.calls[1][0]).toContain("sig=renewed");
  });

  it("renews before commit when the last block crosses expiry", async () => {
    mocks.stage.mockImplementationOnce(async () => { vi.setSystemTime(start + 61 * 60_000); });
    const renew = vi.fn().mockResolvedValue(authorisation(121, "renewed"));
    await uploadWithRenewal(file(1), authorisation(60), renew, { onClient: vi.fn() });
    expect(mocks.stage).toHaveBeenCalledOnce();
    expect(mocks.commit.mock.calls[0][0]).toContain("sig=renewed");
  });

  it("retries an expired commit once using the identical block list", async () => {
    mocks.commit.mockImplementationOnce(async () => {
      vi.setSystemTime(start + 61 * 60_000);
      throw { statusCode: 403 };
    });
    const renew = vi.fn().mockResolvedValue(authorisation(121, "renewed"));
    await uploadWithRenewal(file(1), authorisation(60), renew, { onClient: vi.fn() });
    expect(mocks.stage).toHaveBeenCalledOnce();
    expect(mocks.commit).toHaveBeenCalledTimes(2);
    expect(mocks.commit.mock.calls[0][1]).toBe(mocks.commit.mock.calls[1][1]);
  });

  it("limits expiry recovery to one retry for the failed request", async () => {
    mocks.stage.mockImplementation(async () => {
      vi.setSystemTime(Date.now() + 61 * 60_000);
      throw { statusCode: 403 };
    });
    const renew = vi.fn().mockResolvedValue(authorisation(121, "renewed"));
    await expect(uploadWithRenewal(file(1), authorisation(60), renew, { onClient: vi.fn() })).rejects.toMatchObject({ statusCode: 403 });
    expect(renew).toHaveBeenCalledOnce();
    expect(mocks.stage).toHaveBeenCalledTimes(2);
    expect(mocks.commit).not.toHaveBeenCalled();
  });

  it("rejects renewal that changes the blob location", async () => {
    vi.setSystemTime(start + 61 * 60_000);
    const renew = vi.fn().mockResolvedValue({ ...authorisation(121), blob_url: "https://other/blob" });
    await expect(uploadWithRenewal(file(1), authorisation(60), renew, { onClient: vi.fn() })).rejects.toThrow("could not be renewed");
    expect(mocks.stage).not.toHaveBeenCalled();
  });

  it("does not repeatedly renew a valid SAS capped at the final session deadline", async () => {
    const renew = vi.fn().mockResolvedValue(authorisation(1, "final"));
    await uploadWithRenewal(file(12), authorisation(1), renew, { onClient: vi.fn() });
    expect(renew).toHaveBeenCalledOnce();
    expect(mocks.stage).toHaveBeenCalledTimes(12);
    expect(mocks.commit).toHaveBeenCalledOnce();
  });

  it("keeps reporting progress during a slow block without double counting retries", async () => {
    const progress = vi.fn();
    mocks.stage.mockImplementationOnce(async (_url, _id, _body, _size, options) => {
      options.onProgress({ loadedBytes: 1024 });
      vi.setSystemTime(start + 61 * 60_000);
      throw { statusCode: 403 };
    }).mockImplementationOnce(async (_url, _id, _body, _size, options) => {
      options.onProgress({ loadedBytes: 512 });
    });
    await uploadWithRenewal(file(1), authorisation(60), vi.fn().mockResolvedValue(authorisation(121)), { onClient: vi.fn(), onProgress: progress });
    expect(progress.mock.calls.map((call) => call[0])).toEqual([1024, 1024, 4 * 1024 * 1024]);
  });

  it("does not misclassify a non-expired 403 as token expiry", async () => {
    const forbidden = { statusCode: 403, code: "AuthorizationPermissionMismatch" };
    mocks.stage.mockRejectedValueOnce(forbidden);
    const renew = vi.fn();
    await expect(uploadWithRenewal(file(1), authorisation(60), renew, { onClient: vi.fn() })).rejects.toBe(forbidden);
    expect(renew).not.toHaveBeenCalled();
    expect(mocks.commit).not.toHaveBeenCalled();
  });

  it("stops at renewal failure without committing or restarting completed blocks", async () => {
    mocks.stage.mockImplementation(async () => { vi.setSystemTime(start + 61 * 60_000); });
    const expired = new Error("Upload session expired; recording retained");
    const renew = vi.fn().mockRejectedValue(expired);
    await expect(uploadWithRenewal(file(1), authorisation(60), renew, { onClient: vi.fn() })).rejects.toBe(expired);
    expect(mocks.stage).toHaveBeenCalledOnce();
    expect(mocks.commit).not.toHaveBeenCalled();
  });

  it("does not commit when cancellation occurs after the last block", async () => {
    const controller = new AbortController();
    mocks.stage.mockImplementationOnce(async () => { controller.abort(); });
    await expect(uploadWithRenewal(file(1), authorisation(60), vi.fn(), { signal: controller.signal, onClient: vi.fn() })).rejects.toMatchObject({ name: "AbortError" });
    expect(mocks.commit).not.toHaveBeenCalled();
  });
});
