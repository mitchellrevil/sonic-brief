import { act, renderHook } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { useMediaUpload } from "./useMediaUpload";
import type * as attachmentApi from "../../attachments/api";
import {
  createQueryClient,
  createQueryClientWrapper,
} from "@/tests/test-utils";

const api = vi.hoisted(() => ({
  create: vi.fn(),
  get: vi.fn(),
  upload: vi.fn(),
  start: vi.fn(),
  single: vi.fn(),
}));
vi.mock("../../attachments/api", async (original) => ({
  ...(await original<typeof attachmentApi>()),
  createAttachmentJob: api.create,
  getAttachmentJob: api.get,
  uploadAttachment: api.upload,
  startAttachmentJob: api.start,
}));
vi.mock("@/features/recordings/data/api", () => ({
  uploadFile: api.single,
  isUploadCancelledError: () => false,
}));

const files = [
  new File(["first"], "first.txt"),
  new File(["second"], "second.txt"),
];
beforeEach(() => {
  vi.clearAllMocks();
  api.create.mockResolvedValue({
    id: "batch",
    status: "uploaded",
    document_draft: true,
    documents: files.map((file, index) => ({
      id: String(index),
      file_name: file.name,
      status: "pending",
    })),
  });
  api.get.mockResolvedValue(undefined);
  api.start.mockResolvedValue(undefined);
  const uploaded = new Set<string>();
  api.upload.mockImplementation((jobId: string, id: string) => {
    uploaded.add(id);
    return Promise.resolve({
      id: jobId,
      status: "uploaded",
      document_draft: true,
      documents: files.map((file, index) => ({
        id: String(index),
        file_name: file.name,
        status: uploaded.has(String(index)) ? "uploaded" : "pending",
      })),
    });
  });
  api.single.mockResolvedValue({ job_id: "single" });
});

function show() {
  return renderHook(() => useMediaUpload(), {
    wrapper: createQueryClientWrapper(createQueryClient()),
  });
}

it("submits all selected attachments through one draft and shared template", async () => {
  const { result } = show();
  act(() => result.current.handleFilesSelect(files));
  await act(async () =>
    result.current.onSubmit({
      mediaFile: files[0],
      promptCategory: "category",
      promptSubcategory: "template",
    }),
  );
  expect(api.create).toHaveBeenCalledExactlyOnceWith(files, {
    prompt_category_id: "category",
    prompt_subcategory_id: "template",
    pre_session_form_data: {},
  });
  expect(api.upload).toHaveBeenCalledTimes(2);
  expect(api.single).not.toHaveBeenCalled();
  expect(api.start).toHaveBeenCalledExactlyOnceWith("batch");
  expect(result.current.batchUpload.jobId).toBeNull();
  expect(result.current.selectedFiles).toEqual([]);
  expect(result.current.uploadSuccessJobId).toBe("batch");
});

it("removing an attachment returns to the existing single-file upload path", async () => {
  const { result } = show();
  act(() => result.current.handleFilesSelect(files));
  act(() => result.current.removeSelectedFile(0));
  expect(result.current.selectedFiles).toEqual([files[1]]);
  expect(result.current.form.getValues("mediaFile")).toBe(files[1]);
  await act(async () =>
    result.current.onSubmit({
      mediaFile: files[1],
      promptCategory: "category",
      promptSubcategory: "template",
    }),
  );
  expect(api.single).toHaveBeenCalledOnce();
  expect(api.create).not.toHaveBeenCalled();
  expect(result.current.uploadSuccessJobId).toBe("single");
});


it("keeps uploaded siblings when one transfer fails", async () => {
  api.upload.mockRejectedValueOnce(new Error("connection interrupted"));
  const { result } = show();
  act(() => result.current.handleFilesSelect(files));
  await act(async () =>
    result.current.onSubmit({
      mediaFile: files[0],
      promptCategory: "category",
      promptSubcategory: "template",
    }),
  );
  expect(api.upload).toHaveBeenCalledTimes(2);
  expect(result.current.batchUpload.jobId).toBe("batch");
  expect(result.current.batchUpload.interruptedFiles).toEqual({
    "0": "connection interrupted",
  });
  act(() =>
    result.current.handleFilesSelect([
      new File(["replacement"], "replacement.txt"),
    ]),
  );
  expect(result.current.selectedFiles).toEqual(files);
});

it("rejects more than ten attachments without creating a job", () => {
  const { result } = show();
  act(() =>
    result.current.handleFilesSelect(
      Array.from({ length: 11 }, () => files[0]),
    ),
  );
  expect(api.create).not.toHaveBeenCalled();
  expect(result.current.form.getFieldState("mediaFile").error?.message).toBe(
    "Choose no more than 10 files.",
  );
});

it("adds files across selections and keeps explicit replacement separate", () => {
  const { result } = show();
  act(() => result.current.handleFilesSelect([files[0]]));
  act(() => result.current.handleFilesSelect([files[1]]));
  expect(result.current.selectedFiles).toEqual(files);
  expect(result.current.form.getValues("mediaFile")).toBe(files[0]);
  act(() => result.current.removeSelectedFile(0));
  expect(result.current.form.getValues("mediaFile")).toBe(files[1]);
  act(() => result.current.handleFilesSelect([files[0]], true));
  expect(result.current.selectedFiles).toEqual([files[0]]);
});
