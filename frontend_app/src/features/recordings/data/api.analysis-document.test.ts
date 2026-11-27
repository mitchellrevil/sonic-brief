import { beforeEach, describe, expect, it, vi } from "vitest";
import { downloadAnalysisDocument, updateAnalysisDocument } from "./api";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
}));

vi.mock("@/shared/api/client/httpClient", () => ({
  httpClient: { get: mocks.get, put: mocks.put },
  directBackendClient: { post: vi.fn() },
}));
vi.mock("@/lib/telemetry", () => ({
  captureException: vi.fn(),
  exposeFeature: vi.fn(),
  featureEvent: vi.fn(() => "action-1"),
}));

describe("analysis document SAS query stripping", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mocks.get.mockResolvedValue({ data: new Blob(["# Summary"]) });
    mocks.put.mockResolvedValue({
      data: { status: "success", message: "ok", document_url: "", updated_at: "" },
    });
  });

  it("strips SAS query parameters before calling GET analysis-document", async () => {
    const sasUrl =
      "https://example-storage.blob.core.windows.net/recordingscontainer/direct-completions/job-1/analysis.md?st=2026-11-24&sig=super-secret-token";

    await downloadAnalysisDocument("job-1", sasUrl);

    expect(mocks.get).toHaveBeenCalledWith(
      "/api/v1/jobs/job-1/analysis-document",
      {
        params: {
          analysis_file_path:
            "https://example-storage.blob.core.windows.net/recordingscontainer/direct-completions/job-1/analysis.md",
        },
        responseType: "blob",
      },
    );
  });

  it("strips SAS query parameters before calling PUT analysis-document", async () => {
    const sasUrl =
      "https://example-storage.blob.core.windows.net/recordingscontainer/direct-completions/job-1/analysis.md?sig=secret#section";

    await updateAnalysisDocument("job-1", "# Edited", sasUrl);

    expect(mocks.put).toHaveBeenCalledWith(
      "/api/v1/jobs/job-1/analysis-document",
      {
        markdown_content: "# Edited",
        analysis_file_path:
          "https://example-storage.blob.core.windows.net/recordingscontainer/direct-completions/job-1/analysis.md",
      },
      { headers: { "X-Activity-ID": "action-1" } },
    );
  });
});
