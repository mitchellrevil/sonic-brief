import { describe, expect, it, vi } from "vitest";
import { readAgUiTextStream } from "@/shared/agent-chat/ag-ui-stream";

describe("readAgUiTextStream", () => {
  it("collects AG-UI text deltas and exposes custom events", async () => {
    const onEvent = vi.fn();
    const response = new Response(
      [
        'data: {"type":"TEXT_MESSAGE_CONTENT","delta":"Hello"}\n\n',
        'data: {"type":"PROMPT_CHANGED","promptId":"prompt-1"}\n\n',
        'data: {"type":"TEXT_MESSAGE_CONTENT","delta":" world"}\n\n',
        'data: {"type":"RUN_FINISHED"}\n\n',
      ].join(""),
    );

    const text = await readAgUiTextStream(response, { onEvent });

    expect(text).toBe("Hello world");
    expect(onEvent).toHaveBeenCalledWith({
      type: "PROMPT_CHANGED",
      promptId: "prompt-1",
    });
  });

  it("emits tool invocation updates from AG-UI tool events", async () => {
    const onToolInvocation = vi.fn();
    const response = new Response(
      [
        'data: {"type":"TOOL_CALL_START","toolCallId":"tool-1","toolCallName":"read_selected_folder"}\n\n',
        'data: {"type":"TOOL_CALL_ARGS","toolCallId":"tool-1","delta":"{\\"limit\\":100}"}\n\n',
        'data: {"type":"TOOL_CALL_END","toolCallId":"tool-1"}\n\n',
        'data: {"type":"TOOL_CALL_RESULT","toolCallId":"tool-1","content":"{\\"count\\":2}"}\n\n',
        'data: {"type":"RUN_FINISHED"}\n\n',
      ].join(""),
    );

    await readAgUiTextStream(response, { onToolInvocation });

    expect(onToolInvocation).toHaveBeenLastCalledWith({
      id: "tool-1",
      name: "read_selected_folder",
      status: "completed",
      args: '{"limit":100}',
      result: '{"count":2}',
    });
  });

  it("emits approval-required tool invocations from function approval requests", async () => {
    const onToolInvocation = vi.fn();
    const response = new Response(
      [
        'data: {"type":"CUSTOM","name":"function_approval_request","value":{"id":"approval-1","functionCall":{"callId":"tool-1","name":"create_prompt","arguments":{"name":"Review"}}}}\n\n',
        'data: {"type":"RUN_FINISHED"}\n\n',
      ].join(""),
    );

    await readAgUiTextStream(response, { onToolInvocation });

    expect(onToolInvocation).toHaveBeenCalledWith({
      id: "tool-1",
      name: "create_prompt",
      status: "approval_required",
      args: '{"name":"Review"}',
      approval: {
        id: "approval-1",
        callId: "tool-1",
        name: "create_prompt",
        arguments: { name: "Review" },
      },
    });
  });

  it("hides internal confirm_changes tool events", async () => {
    const onToolInvocation = vi.fn();
    const response = new Response(
      [
        'data: {"type":"TOOL_CALL_START","toolCallId":"confirm-1","toolCallName":"confirm_changes"}\n\n',
        'data: {"type":"TOOL_CALL_ARGS","toolCallId":"confirm-1","delta":"{}"}\n\n',
        'data: {"type":"TOOL_CALL_END","toolCallId":"confirm-1"}\n\n',
        'data: {"type":"RUN_FINISHED"}\n\n',
      ].join(""),
    );

    await readAgUiTextStream(response, { onToolInvocation });

    expect(onToolInvocation).not.toHaveBeenCalled();
  });

  it("rejects a failure inside HTTP 200 and reports its first error once", async () => {
    const onError = vi.fn();
    const response = new Response(
      [
        'data: {"type":"RUN_ERROR","message":"Controlled stream failure"}\n\n',
        'data: {"type":"RUN_ERROR","message":"Repeated failure"}\n\n',
      ].join(""),
    );
    expect(response.status).toBe(200);
    await expect(readAgUiTextStream(response, { onError })).rejects.toThrow(
      "Controlled stream failure",
    );
    expect(onError).toHaveBeenCalledExactlyOnceWith(
      "Controlled stream failure",
    );
  });

  it.each(["", 'data: {"type":"TEXT_MESSAGE_CONTENT","delta":"Partial"}\n\n'])(
    "rejects EOF without a terminal completion event",
    async (body) => {
      await expect(readAgUiTextStream(new Response(body))).rejects.toThrow(
        "Chat stream ended before completion",
      );
    },
  );

  it("preserves a final completion event split across network chunks", async () => {
    const bytes = new TextEncoder().encode(
      'data: {"type":"TEXT_MESSAGE_CONTENT","delta":"£"}\n\ndata: {"type":"RUN_FINISHED"}',
    );
    const body = new ReadableStream({
      start(controller) {
        for (const byte of bytes) controller.enqueue(new Uint8Array([byte]));
        controller.close();
      },
    });
    await expect(readAgUiTextStream(new Response(body))).resolves.toBe("£");
    expect(body.locked).toBe(false);
  });

  it("preserves intentional aborts for caller cancellation classification", async () => {
    const cancellation = new DOMException("Cancelled", "AbortError");
    const body = new ReadableStream({
      start(controller) {
        controller.error(cancellation);
      },
    });
    const onError = vi.fn();
    await expect(
      readAgUiTextStream(new Response(body), { onError }),
    ).rejects.toBe(cancellation);
    expect(onError).not.toHaveBeenCalled();
    expect(body.locked).toBe(false);
  });

  it("preserves legacy completion without waiting for the transport to close", async () => {
    const body = new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode("data: [DONE]\n\n"));
      },
    });
    await expect(readAgUiTextStream(new Response(body))).resolves.toBe("");
    expect(body.locked).toBe(false);
  });

  it("propagates handler failures instead of interpreting them as text", async () => {
    const failure = new TypeError("Controlled application failure");
    const onTextDelta = vi.fn();
    const response = new Response('data: {"type":"RUN_STARTED"}\n\n');
    await expect(
      readAgUiTextStream(response, {
        onEvent() {
          throw failure;
        },
        onTextDelta,
      }),
    ).rejects.toBe(failure);
    expect(onTextDelta).not.toHaveBeenCalled();
  });
});
