import { beforeEach, describe, expect, it, vi } from "vitest";
import { uploadFile } from "@/features/recordings/data/api";

const mocks = vi.hoisted(() => ({
  post: vi.fn(),
  queueRecording: vi.fn(),
  featureEvent: vi.fn(),
  captureException: vi.fn(),
}));
const actionId = "11111111-1111-4111-8111-111111111111";
vi.mock("@/shared/api/client/httpClient", () => ({
  httpClient: { post: mocks.post },
  directBackendClient: { post: mocks.post },
}));
vi.mock("@/lib/pwa-queue", () => ({ queueRecording: mocks.queueRecording }));
vi.mock("@/lib/online-status", () => ({ isOnline: vi.fn(() => Promise.resolve(false)) }));
vi.mock("@/lib/telemetry", () => ({
  exposeFeature: vi.fn(),
  featureEvent: mocks.featureEvent,
  captureException: mocks.captureException,
}));

describe("upload activity across delivery fallbacks", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mocks.featureEvent.mockReturnValue(actionId);
    mocks.queueRecording.mockResolvedValue("queued");
  });
  const file = () => new File(["synthetic"], "acceptance.txt", { type: "text/plain" });

  it.each([false, true])("keeps the original action and source metadata when queued offline (multipart=%s)", async (multipart) => {
    if (multipart) mocks.post.mockRejectedValueOnce({ response: { status: 404 } });
    mocks.post.mockRejectedValueOnce({ message: "Network Error", code: "ERR_NETWORK" });
    const metadata = { recording_settings: { capture_mode: "microphone" as const } };
    const result = await uploadFile(file(), "category", "template", undefined, undefined, metadata);
    expect(result.queued).toBe(true);
    expect(mocks.queueRecording.mock.calls[0][1].uploadMetadata).toEqual({ ...metadata, activity_action_id: actionId });
    expect(mocks.featureEvent).not.toHaveBeenCalledWith("submission", "failed", expect.anything(), actionId);
  });

  it("separates intentional cancellation from unexpected failure", async () => {
    mocks.post.mockRejectedValueOnce({ name: "AbortError" });
    await expect(uploadFile(file(), "category", "template")).rejects.toMatchObject({ name: "UploadCancelledError" });
    expect(mocks.featureEvent).toHaveBeenCalledWith("submission", "cancelled", expect.anything(), actionId);
    expect(mocks.captureException).not.toHaveBeenCalled();
  });

  it("reports queue persistence failure without masking the upload error", async () => {
    const networkError = { message: "Network Error", code: "ERR_NETWORK" };
    const queueError = new Error("Synthetic storage failure");
    mocks.post.mockRejectedValueOnce(networkError);
    mocks.queueRecording.mockRejectedValueOnce(queueError);
    await expect(uploadFile(file(), "category", "template")).rejects.toBe(networkError);
    expect(mocks.featureEvent).toHaveBeenCalledWith("offline_queue", "failed", expect.anything(), actionId);
    expect(mocks.captureException).toHaveBeenCalledWith(queueError, { action_id: actionId });
  });
});
