import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { FormEvent } from "react";
import { useRecordingAnalysisChat } from "@/features/recordings/agent-chat/useRecordingAnalysisChat";
import { streamChatResponse } from "@/features/recordings/data/recording-analysis-chat";
import { captureException, featureEvent } from "@/lib/telemetry";

vi.mock("@/features/recordings/data/recording-analysis-chat", () => ({
  getChatHistory: vi.fn().mockResolvedValue({ chat_history: [] }),
  saveChatMessage: vi.fn().mockResolvedValue(undefined),
  clearChatHistory: vi.fn().mockResolvedValue(undefined),
  streamChatResponse: vi.fn(),
}));
vi.mock("@/lib/telemetry", () => ({
  captureException: vi.fn(),
  exposeFeature: vi.fn(),
  featureEvent: vi.fn(),
  newActionId: () => "11111111-1111-4111-8111-111111111111",
}));
vi.mock("sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

describe("recording chat stream outcomes", () => {
  beforeEach(() => vi.clearAllMocks());

  it.each([
    {
      body: 'data: {"type":"RUN_ERROR","message":"Controlled failure"}\n\n',
      message: "Controlled failure",
    },
    {
      body: 'data: {"type":"TEXT_MESSAGE_CONTENT","delta":"Partial response"}\n\n',
      message: "Chat stream ended before completion",
    },
  ])(
    "reports HTTP 200 stream failure once: $message",
    async ({ body, message }) => {
      vi.mocked(streamChatResponse).mockResolvedValueOnce(new Response(body));
      const { result } = renderHook(() =>
        useRecordingAnalysisChat({ jobId: "job" }),
      );
      act(() => result.current.setInput("Synthetic acceptance"));
      await act(async () => {
        await result.current.handleSubmit({
          preventDefault: vi.fn(),
        } as unknown as FormEvent);
      });
      expect(result.current.error).toBe(message);
      expect(result.current.isLoading).toBe(false);
      expect(captureException).toHaveBeenCalledExactlyOnceWith(
        expect.any(Error),
        {
          job_id: "job",
          action_id: "11111111-1111-4111-8111-111111111111",
        },
      );
    },
  );

  it("keeps intentional cancellation separate from diagnostic failures", async () => {
    vi.mocked(streamChatResponse).mockRejectedValueOnce(
      new DOMException("Cancelled", "AbortError"),
    );
    const { result } = renderHook(() =>
      useRecordingAnalysisChat({ jobId: "job" }),
    );
    act(() => result.current.setInput("Synthetic acceptance"));
    await act(async () => {
      await result.current.handleSubmit({
        preventDefault: vi.fn(),
      } as unknown as FormEvent);
    });
    expect(captureException).not.toHaveBeenCalled();
    expect(featureEvent).toHaveBeenCalledWith(
      "analysis_chat",
      "cancelled",
      { job_id: "job" },
      "11111111-1111-4111-8111-111111111111",
    );
    expect(result.current.error).toBeNull();
    expect(result.current.isLoading).toBe(false);
  });

  it("recognises cancellation when the fetch client wraps the abort error", async () => {
    vi.mocked(streamChatResponse).mockImplementationOnce(
      (_job, _message, _history, _tokens, _approval, _action, signal) =>
        new Promise((_resolve, reject) => {
          signal?.addEventListener(
            "abort",
            () => reject(new Error("Wrapped cancellation")),
            { once: true },
          );
        }),
    );
    const { result } = renderHook(() =>
      useRecordingAnalysisChat({ jobId: "job" }),
    );
    act(() => result.current.setInput("Synthetic acceptance"));
    let submission = Promise.resolve();
    await act(async () => {
      submission = result.current.handleSubmit({
        preventDefault: vi.fn(),
      } as unknown as FormEvent);
      await Promise.resolve();
    });
    await waitFor(() => expect(streamChatResponse).toHaveBeenCalled());
    await act(async () => {
      result.current.handleCancel();
      await submission;
    });
    expect(captureException).not.toHaveBeenCalled();
    expect(featureEvent).toHaveBeenCalledWith(
      "analysis_chat",
      "cancelled",
      { job_id: "job" },
      "11111111-1111-4111-8111-111111111111",
    );
    expect(result.current.isLoading).toBe(false);
  });
});
