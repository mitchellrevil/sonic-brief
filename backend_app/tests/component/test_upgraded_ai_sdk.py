"""Run the real SDK/agent adapters against synthetic HTTP responses."""

import json

import httpx
import pytest
from openai import AsyncOpenAI

from app.services.agent_chat.runner_registry import ag_ui_agent_runners
from app.services.agent_chat.streaming import stream_agent_chat_events
from app.services.jobs.chatbot_service import ChatBotService


@pytest.mark.asyncio
async def test_responses_completion_uses_real_sdk_serialization_and_parsing():
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "resp-test", "object": "response", "created_at": 1,
            "status": "completed", "model": "gpt-5.6-luna",
            "output": [{"id": "msg-test", "type": "message", "role": "assistant",
                        "status": "completed", "content": [
                            {"type": "output_text", "text": "Synthetic answer", "annotations": []}]}],
        })

    service = ChatBotService(azure_endpoint="https://openai.test", api_key="synthetic")
    await service.client.close()
    async with AsyncOpenAI(api_key="synthetic", base_url="https://openai.test/openai/v1",
                           http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond))) as client:
        service.client = client
        response_ids = []
        assert await service.chat_complete("Hello", on_response_id=response_ids.append) == "Synthetic answer"
        assert response_ids == ["resp-test"]
        assert requests[0]["model"] == "gpt-5.6-luna"
        assert "temperature" not in requests[0]


@pytest.mark.asyncio
async def test_agent_framework_ag_ui_stream_uses_real_upgraded_adapters():
    def respond(request):
        payload = json.loads(request.content)
        assert request.url.path == "/openai/v1/responses"
        assert payload["stream"] is True
        response = {
            "id": "resp-test", "object": "response", "created_at": 1,
            "status": "in_progress", "model": "gpt-5.6-luna", "output": [],
        }
        part = {"type": "output_text", "text": "Synthetic answer", "annotations": []}
        item = {"id": "msg-test", "type": "message", "role": "assistant",
                "status": "completed", "content": [part]}
        events = [
            {"type": "response.created", "response": response},
            {"type": "response.output_item.added", "output_index": 0,
             "item": {**item, "status": "in_progress", "content": []}},
            {"type": "response.content_part.added", "item_id": "msg-test", "output_index": 0,
             "content_index": 0, "part": {**part, "text": ""}},
            {"type": "response.output_text.delta", "item_id": "msg-test", "output_index": 0,
             "content_index": 0, "delta": "Synthetic answer", "logprobs": []},
            {"type": "response.output_text.done", "item_id": "msg-test", "output_index": 0,
             "content_index": 0, "text": "Synthetic answer", "logprobs": []},
            {"type": "response.content_part.done", "item_id": "msg-test", "output_index": 0,
             "content_index": 0, "part": part},
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": {**response, "status": "completed", "output": [item]}},
        ]
        body = "".join(f"data: {json.dumps({**event, 'sequence_number': index})}\n\n"
                       for index, event in enumerate(events))
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text=body)

    service = ChatBotService(azure_endpoint="https://openai.test", api_key="synthetic")
    await service.client.close()
    async with AsyncOpenAI(api_key="synthetic", base_url="https://openai.test/openai/v1",
                           http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond))) as client:
        service.client = client
        agent = service.build_agent(instructions="Return a synthetic answer")
        key = ("regression", "synthetic-user")
        try:
            events = [event async for event in stream_agent_chat_events(
                runner_key=key, agent=agent, thread_id="synthetic-thread",
                messages=[{"id": "message-1", "role": "user", "content": "Hello"}],
            )]
            assert any(getattr(event, "delta", None) == "Synthetic answer" for event in events)
            assert events[-1].type.value == "RUN_FINISHED"
        finally:
            ag_ui_agent_runners.discard(key)
