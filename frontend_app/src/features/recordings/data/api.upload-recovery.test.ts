import { beforeEach, describe, expect, it, vi } from "vitest";
import { uploadFile } from "./api";
import { ApiError } from "@/lib/errors/ApiError";
import { NetworkError } from "@/lib/errors/NetworkError";

const mocks = vi.hoisted(() => ({
  post: vi.fn(),
  multipart: vi.fn(),
  upload: vi.fn(),
  online: vi.fn(),
  queue: vi.fn(),
}));
vi.mock("@azure/storage-blob", () => ({
  BlockBlobClient: class {
    uploadData = mocks.upload;
  },
}));
vi.mock("@/shared/api/client/httpClient", () => ({
  httpClient: { post: mocks.post },
  directBackendClient: { post: mocks.multipart },
}));
vi.mock("@/lib/online-status", () => ({ isOnline: mocks.online }));
vi.mock("@/lib/pwa-queue", () => ({ queueRecording: mocks.queue }));
vi.mock("@/lib/telemetry", () => ({
  captureException: vi.fn(),
  exposeFeature: vi.fn(),
  featureEvent: vi.fn(),
}));
const file = new File(["synthetic audio"], "clip.wav", { type: "audio/wav" });
const upload = () => uploadFile(file, "category", "template");

describe("upload recovery", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mocks.post.mockResolvedValue({
      data: {
        sas_url: "https://storage.example/clip.wav",
        blob_url: "https://storage.example/clip.wav",
      },
    });
    mocks.multipart.mockResolvedValue({ data: { id: "job-1" } });
    mocks.online.mockResolvedValue(false);
    mocks.queue.mockResolvedValue("queued-source");
  });

  it.each([404, 405])(
    "uses multipart for a mapped token endpoint %s",
    async (status) => {
      mocks.post.mockRejectedValueOnce(new ApiError("Unavailable", { status }));
      expect((await upload()).job_id).toBe("job-1");
      expect(mocks.multipart).toHaveBeenCalledOnce();
      expect(mocks.upload).not.toHaveBeenCalled();
    },
  );

  it("does not fall back to multipart if finalisation returns 404", async () => {
    const error = new ApiError("Missing job", { status: 404 });
    mocks.post
      .mockResolvedValueOnce({
        data: { sas_url: "https://storage.example/clip.wav", blob_url: "https://storage.example/clip.wav", filename: "clip.wav" },
      })
      .mockRejectedValueOnce(error);
    await expect(upload()).rejects.toBe(error);
    expect(mocks.multipart).not.toHaveBeenCalled();
  });

  it.each([
    new NetworkError("You appear to be offline.", { isOffline: true }),
    { name: "RestError", code: "REQUEST_SEND_ERROR" },
  ])("retains an offline transport failure", async (error) => {
    mocks.upload.mockRejectedValueOnce(error);
    expect((await upload()).queued).toBe(true);
    expect(mocks.queue).toHaveBeenCalledWith(
      file,
      expect.objectContaining({ fileName: "clip.wav" }),
    );
  });

  it("propagates an online Blob transport failure", async () => {
    mocks.online.mockResolvedValue(true);
    const error = { code: "REQUEST_SEND_ERROR" };
    mocks.upload.mockRejectedValueOnce(error);
    await expect(upload()).rejects.toBe(error);
    expect(mocks.queue).not.toHaveBeenCalled();
  });

  it("never creates another queue entry during synchronisation", async () => {
    const error = new NetworkError("Network request failed.");
    mocks.upload.mockRejectedValueOnce(error);
    await expect(
      uploadFile(
        file,
        "category",
        "template",
        undefined,
        undefined,
        undefined,
        undefined,
        undefined,
        { queueWhenOffline: false },
      ),
    ).rejects.toBe(error);
    expect(mocks.queue).not.toHaveBeenCalled();
  });

  it("recognises mapped offline errors in multipart fallback", async () => {
    mocks.post.mockRejectedValueOnce(
      new ApiError("Unavailable", { status: 405 }),
    );
    mocks.multipart.mockRejectedValueOnce(
      new NetworkError("You appear to be offline."),
    );
    expect((await upload()).queued).toBe(true);
    expect(mocks.queue).toHaveBeenCalledOnce();
  });

  it("does not requeue an offline multipart sync attempt", async () => {
    mocks.post.mockRejectedValueOnce(
      new ApiError("Unavailable", { status: 405 }),
    );
    const error = new NetworkError("You appear to be offline.");
    mocks.multipart.mockRejectedValueOnce(error);
    await expect(
      uploadFile(
        file,
        "category",
        "template",
        undefined,
        undefined,
        undefined,
        undefined,
        undefined,
        { queueWhenOffline: false },
      ),
    ).rejects.toBe(error);
    expect(mocks.queue).not.toHaveBeenCalled();
  });

  it.each([401, 403, 429, 500])(
    "does not queue or fall back on HTTP %s",
    async (status) => {
      const error = new ApiError("Failed", { status });
      mocks.post.mockRejectedValueOnce(error);
      await expect(upload()).rejects.toBe(error);
      expect(mocks.queue).not.toHaveBeenCalled();
      expect(mocks.multipart).not.toHaveBeenCalled();
    },
  );
});
