import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { useAttachmentUpload } from "../attachments/useAttachmentUpload";
import { BatchUploadProgress } from "./BatchUploadProgress";
import { JobRecoveryPanel } from "./JobRecoveryPanel";

const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  delete: vi.fn(),
  accepted: vi.fn(),
  uploadData: vi.fn(),
  stageBlock: vi.fn(),
  commitBlockList: vi.fn(),
}));
// jsdom cannot decode media metadata from the synthetic WAV.
vi.mock(import("@/lib/file-utils"), async (importOriginal) => ({
  ...await importOriginal(),
  validateAndGetAudioMetadata: vi.fn().mockResolvedValue({ isValid: true, duration: 120 }),
}));
vi.mock("@azure/storage-blob", () => ({
  BlockBlobClient: class {
    uploadData = api.uploadData;
    stageBlock = api.stageBlock;
    commitBlockList = api.commitBlockList;
  },
}));
vi.mock("@/shared/api/client/httpClient", () => ({
  httpClient: api,
  directBackendClient: api,
}));
const failure = {
  reason: "Temporary service problem.",
  retryable: true,
  next_action: "Retry once.",
};
let job: Record<string, unknown>;
beforeEach(() => {
  vi.clearAllMocks();
  job = {
    id: "job",
    status: "completed",
    is_owned: true,
    documents: [
      {
        id: "one",
        source_id: "D1",
        file_name: "first.txt",
        status: "processed",
        processing_retry_count: 0,
        upload_retry_count: 0,
      },
      {
        id: "two",
        source_id: "D2",
        file_name: "second.txt",
        status: "processing_failed",
        processing_retry_count: 0,
        upload_retry_count: 0,
        failure,
      },
    ],
  };
  api.get.mockImplementation(() => Promise.resolve({ data: { job } }));
  api.post.mockResolvedValue({});
  api.uploadData.mockResolvedValue(undefined);
});

function sas(filename: string, renewable = false) {
  return {
    data: {
      sas_url: `https://example.invalid/recordings/${filename}?signed`,
      blob_url: `https://example.invalid/recordings/${filename}`,
      filename,
      expiry: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
      upload_grant: renewable ? "test-upload-grant" : undefined,
    },
  };
}
function AttachmentUploadHarness() {
  const upload = useAttachmentUpload();
  const finish = (jobId: string) => {
    upload.reset();
    api.accepted(jobId);
  };
  return (
    <>
      <input
        aria-label="Choose documents"
        type="file"
        multiple
        onChange={(event) => {
          void upload.upload(Array.from(event.target.files || []), {
            prompt_category_id: "category",
            prompt_subcategory_id: "template",
            pre_session_form_data: {},
          }).then((jobId) => {
            if (jobId) finish(jobId);
          });
        }}
      />
      {(upload.busy || upload.jobId) && (
        <BatchUploadProgress
          batch={upload}
          files={selectedFiles}
          onBack={() => {}}
          onReset={upload.reset}
          onStarted={finish}
        />
      )}
    </>
  );
}

const selectedFiles = [
  new File(["first"], "first.txt"),
  new File(["second"], "second.txt"),
];

function show(status = "Uploaded") {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <JobRecoveryPanel jobId="job" statusControl={<span>{status}</span>} />
    </QueryClientProvider>,
  );
}

it("keeps a healthy queued job as a plain status badge", async () => {
  job = {
    id: "job",
    status: "queued",
    is_owned: true,
  };

  await act(async () => {
    show("Queued");
  });
  expect(screen.getByText("Queued")).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: /queued|confirm processing/i }),
  ).not.toBeInTheDocument();
  expect(api.post).not.toHaveBeenCalled();
});
it("shows partial success and retries only the failed source", async () => {
  show();
  fireEvent.click(await screen.findByRole("button", { name: "File errors. Error details" }));
  await screen.findByText("second.txt");
  expect(screen.queryByText("first.txt")).not.toBeInTheDocument();
  fireEvent.click(
    await screen.findByRole("button", { name: "Retry document once" }),
  );
  await waitFor(() =>
    expect(api.post).toHaveBeenCalledWith(
      expect.stringContaining("/job/retry?document_id=two"),
    ),
  );
});
it("retains exhausted limits on a fresh mount", async () => {
  (job.documents as Array<Record<string, unknown>>)[1].processing_retry_count =
    1;
  show();
  fireEvent.click(await screen.findByRole("button", { name: "File errors. Error details" }));
  await screen.findByText("second.txt");
  expect(
    screen.queryByRole("button", { name: "Retry document once" }),
  ).not.toBeInTheDocument();
  expect(screen.getByText(/manual retry has been used/)).toBeInTheDocument();
});
it("does not offer retry for permanent failures or shared viewers", async () => {
  job.is_owned = false;
  show();
  fireEvent.click(await screen.findByRole("button", { name: "File errors. Error details" }));
  await screen.findByText("second.txt");
  expect(
    screen.queryByRole("button", { name: "Retry document once" }),
  ).not.toBeInTheDocument();
});
it("offers explicit continue and removal while preserving uploaded files", async () => {
  job.document_draft = true;
  job.status = "uploaded";
  const docs = job.documents as Array<Record<string, unknown>>;
  docs[0].status = "uploaded";
  docs[1].status = "upload_failed";
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Upload incomplete. Resume upload" }));
  expect(screen.getByRole("button", { name: "Remove second.txt" })).toBeEnabled();
  fireEvent.click(
    await screen.findByRole("button", {
      name: "Continue with successful files",
    }),
  );
  await waitFor(() =>
    expect(api.post).toHaveBeenCalledWith(
      expect.stringContaining("/job/start"),
    ),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});
it("offers the supported single-job retry", async () => {
  job = {
    id: "job",
    status: "failed",
    is_owned: true,
    can_retry: true,
    failure,
  };
  show();
  const badge = await screen.findByRole("button", { name: "Failed. Error details" });
  expect(badge.querySelector(".lucide-chevron-down")).not.toBeNull();
  expect(screen.queryByText(failure.reason)).not.toBeInTheDocument();
  fireEvent.click(badge);
  expect(screen.getByRole("dialog", { name: "Error details" })).toHaveTextContent(failure.reason);
  fireEvent.click(await screen.findByRole("button", { name: "Retry once" }));
  await waitFor(() =>
    expect(api.post).toHaveBeenCalledWith(
      expect.stringContaining("/job/retry"),
    ),
  );
});

it("shows a saved draft with no confirmed sources as an incomplete upload", async () => {
  job.document_draft = true;
  job.status = "uploaded";
  const documents = job.documents as Array<Record<string, unknown>>;
  for (const document of documents) {
    document.status = "pending";
    delete document.failure;
  }

  show();
  const badge = await screen.findByRole("button", { name: "Upload incomplete. Resume upload" });
  expect(screen.queryByText("Uploaded")).not.toBeInTheDocument();
  expect(screen.queryByText("first.txt")).not.toBeInTheDocument();

  fireEvent.click(badge);
  expect(screen.getByRole("dialog", { name: "Resume upload" })).toHaveTextContent("0 of 2 files uploaded.");
  expect(screen.getAllByText("Upload not confirmed")).toHaveLength(2);
  expect(screen.getByLabelText("Choose file for first.txt")).toBeEnabled();
  expect(screen.queryByRole("button", { name: /start analysis|continue with successful files/i })).not.toBeInTheDocument();
  expect(api.post).not.toHaveBeenCalled();
});

it("starts analysis after the last source in a saved draft is confirmed", async () => {
  job.document_draft = true;
  job.status = "uploaded";
  const documents = job.documents as Array<Record<string, unknown>>;
  documents[0].status = "uploaded";
  documents[1].status = "pending";
  delete documents[1].failure;
  api.post.mockImplementation((url: string, body) => {
    if (url.endsWith("/request-token")) return Promise.resolve(sas(body.filename));
    if (url.endsWith("/complete")) documents[1].status = "uploaded";
    if (url.endsWith("/start")) {
      job.document_draft = false;
      job.status = "transcribing";
    }
    return Promise.resolve({ data: { ...job, documents: documents.map((doc) => ({ ...doc })) } });
  });

  show();
  fireEvent.click(await screen.findByRole("button", { name: "Upload incomplete. Resume upload" }));
  fireEvent.change(screen.getByLabelText("Choose file for second.txt"), { target: { files: [selectedFiles[1]] } });

  await waitFor(() => expect(api.post).toHaveBeenCalledWith(expect.stringContaining("/job/start")));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

it("uploads each file independently and waits for explicit processing", async () => {
  const documents = job.documents as Array<Record<string, unknown>>;
  const recording = new File([new Uint8Array(31 * 1024 * 1024)], "large.wav");
  documents[0].file_name = recording.name;
  job.document_draft = true;
  job.status = "uploaded";
  documents.forEach((d) => {
    d.status = "pending";
    delete d.failure;
  });
  api.post.mockImplementation((url: string, body) => {
    if (url.endsWith("/document-jobs")) return Promise.resolve({ data: job });
    if (url.endsWith("/request-token")) return Promise.resolve(sas(body.filename, body.filename === recording.name));
    if (body.attachment?.document_id === "one") documents[0].status = "uploaded";
    if (body.attachment?.document_id === "two") {
      documents[1].status = "upload_failed";
      documents[1].failure = failure;
    }
    return Promise.resolve({ data: job });
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AttachmentUploadHarness />
    </QueryClientProvider>,
  );
  fireEvent.change(screen.getByLabelText("Choose documents"), {
    target: {
      files: [recording, selectedFiles[1]],
    },
  });
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(5));
  expect(api.stageBlock).toHaveBeenCalledTimes(8);
  expect(api.stageBlock.mock.calls.reduce((total, [, , size]) => total + size, 0)).toBe(recording.size);
  expect(api.commitBlockList).toHaveBeenCalledOnce();
  expect(api.post).toHaveBeenCalledWith(
    expect.stringMatching(/\/upload\/complete$/),
    {
      blob_url: "https://example.invalid/recordings/large.wav",
      attachment: {
        job_id: "job",
        document_id: "one",
        filename: "large.wav",
        retry: false,
        audio_duration_seconds: 120,
      },
    },
    expect.any(Object),
  );
  expect(
    await screen.findByRole("dialog", { name: "Review uploads" }),
  ).toBeInTheDocument();
  expect(await screen.findByText("Uploaded")).toBeInTheDocument();
  expect(
    await screen.findByText(/Upload failed · Will be left out/),
  ).toBeInTheDocument();
  expect(
    api.post.mock.calls.some(([url]) => String(url).endsWith("/start")),
  ).toBe(false);
  expect(
    await screen.findByRole("button", {
      name: "Continue with successful files",
    }),
  ).toBeEnabled();
});

it("confirms transferred files with the server and retries with the original selection", async () => {
  const documents = job.documents as Array<Record<string, unknown>>;
  job.document_draft = true;
  job.status = "uploaded";
  documents.forEach((document) => {
    document.status = "pending";
    delete document.failure;
  });
  let rejectTransfer: (reason: Error) => void = () => {};
  api.uploadData.mockImplementationOnce((file: File, options) => {
    options.onProgress({ loadedBytes: file.size });
    return new Promise((_resolve, reject) => {
      rejectTransfer = reject;
    });
  });
  api.post.mockImplementation((url: string, body) => {
    if (url.endsWith("/document-jobs")) return Promise.resolve({ data: job });
    if (url.endsWith("/request-token")) return Promise.resolve(sas(body.filename));
    if (body?.attachment?.document_id === "one") documents[0].status = "uploaded";
    if (url.endsWith("/start")) job.document_draft = false;
    return Promise.resolve({
      data: { ...job, documents: documents.map((doc) => ({ ...doc })) },
    });
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AttachmentUploadHarness />
    </QueryClientProvider>,
  );
  fireEvent.change(screen.getByLabelText("Choose documents"), {
    target: { files: selectedFiles },
  });
  expect(await screen.findByText("Confirming upload…")).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: /Continue with successful files/ }),
  ).not.toBeInTheDocument();
  rejectTransfer(new Error("Network Error"));
  const retry = await screen.findByRole("button", {
    name: "Retry upload for first.txt",
  });
  expect(screen.getByText("Network Error")).toBeInTheDocument();
  expect(
    screen.getByRole("button", { name: "Continue with successful files" }),
  ).toBeDisabled();
  fireEvent.click(retry);
  await waitFor(() => {
    const firstAttempts = api.uploadData.mock.calls.filter(([file]) => file === selectedFiles[0]);
    expect(firstAttempts).toHaveLength(2);
  });
  expect(await screen.findByText("Uploaded")).toBeInTheDocument();
  expect(screen.queryByText("Network Error")).not.toBeInTheDocument();
  fireEvent.click(
    screen.getByRole("button", { name: "Continue with successful files" }),
  );
  await waitFor(() => expect(api.accepted).toHaveBeenCalledExactlyOnceWith("job"));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it.each([false, true])(
  "starts a fully uploaded batch automatically and recovers a failed start (%s)",
  async (startFails) => {
    const documents = job.documents as Array<Record<string, unknown>>;
    job.document_draft = true;
    job.status = "uploaded";
    documents.forEach((document) => {
      document.status = "pending";
      delete document.failure;
    });

    let finishStart: () => void = () => {};
    let attempts = 0;
    api.post.mockImplementation((url: string, body) => {
      if (url.endsWith("/request-token")) return Promise.resolve(sas(body.filename));
      if (url.endsWith("/start") && attempts++ === 0) {
        expect(documents.every((document) => document.status === "uploaded")).toBe(true);
        return new Promise((resolve, reject) => {
          finishStart = () => {
            if (startFails) reject(new Error("Could not start analysis"));
            else resolve({ data: { ...job, document_draft: false, status: "queued" } });
          };
        });
      }
      const attachment = documents.find((document) => document.id === body?.attachment?.document_id);
      if (attachment) attachment.status = "uploaded";
      return Promise.resolve({ data: { ...job, documents: documents.map((document) => ({ ...document })) } });
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <AttachmentUploadHarness />
      </QueryClientProvider>,
    );
    fireEvent.change(screen.getByLabelText("Choose documents"), { target: { files: selectedFiles } });

    expect(await screen.findByText("Starting analysis…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /start analysis/i })).not.toBeInTheDocument();
    expect(attempts).toBe(1);
    finishStart();
    if (startFails) {
      const retry = await screen.findByRole("button", { name: "Retry starting analysis" });
      expect(screen.getByRole("alert")).toHaveTextContent("Could not start analysis");
      expect(attempts).toBe(1);
      fireEvent.click(retry);
    }
    await waitFor(() => expect(api.accepted).toHaveBeenCalledExactlyOnceWith("job"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(attempts).toBe(startFails ? 2 : 1);
  },
);
