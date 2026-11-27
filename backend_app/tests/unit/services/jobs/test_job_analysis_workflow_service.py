from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.responses import JSONResponse, StreamingResponse

from backend_app.app.core.errors.domain import PermissionError, ResourceNotFoundError
from backend_app.app.schemas.job_analysis import ReprocessRequest
from backend_app.app.services.jobs.job_analysis_workflow_service import JobAnalysisWorkflowService
from backend_app.app.services.jobs.job_reprocess_service import JobReprocessResult


def _workflow(
    *,
    chat_service: MagicMock | None = None,
    chat_history_service: MagicMock | None = None,
    job_service: MagicMock | None = None,
    reprocess_service: MagicMock | None = None,
    prompt_catalog: MagicMock | None = None,
) -> JobAnalysisWorkflowService:
    return JobAnalysisWorkflowService(
        chat_service=chat_service or MagicMock(),
        chat_history_service=chat_history_service or MagicMock(),
        job_service=job_service or MagicMock(),
        reprocess_service=reprocess_service or MagicMock(),
        prompt_catalog=prompt_catalog or MagicMock(),
    )


@pytest.mark.asyncio
async def test_stream_analysis_chat_returns_streaming_response():
    async def stream(**kwargs):
        yield "data: ok\n\n"

    chat_service = MagicMock()
    chat_service.stream_chat_response = stream

    response = _workflow(chat_service=chat_service).stream_analysis_chat(
        job_id="j1",
        message="hi",
        conversation_history=[],
        max_tokens=100,
        current_user={"id": "u1"},
        ag_ui_messages=None,
        thread_id=None,
        run_id=None,
        state=None,
    )

    assert isinstance(response, StreamingResponse)
    chunks = [chunk async for chunk in response.body_iterator]
    assert chunks == ["data: ok\n\n"]


@pytest.mark.asyncio
async def test_chat_history_methods_allow_owner_and_admin():
    chat_history_service = MagicMock()
    chat_history_service.save_message = AsyncMock(return_value=1)
    chat_history_service.get_history = AsyncMock(return_value=[{"role": "user", "content": "hi"}])
    chat_history_service.clear_history = AsyncMock(return_value=None)
    job = {"id": "j1", "user_id": "owner", "chat_history": [{"role": "user", "content": "hi"}]}

    for current_user in ({"id": "owner"}, {"id": "admin", "permission": "admin"}):
        job_service = MagicMock()
        job_service.get_job = AsyncMock(return_value=job)
        workflow = _workflow(chat_history_service=chat_history_service, job_service=job_service)

        assert isinstance(
            await workflow.save_chat_message(
                job_id="j1",
                role="user",
                content="hello",
                current_user=current_user,
            ),
            JSONResponse,
        )
        assert isinstance(
            await workflow.get_chat_history(job_id="j1", current_user=current_user),
            JSONResponse,
        )
        assert isinstance(
            await workflow.clear_chat_history(job_id="j1", current_user=current_user),
            JSONResponse,
        )

    assert chat_history_service.save_message.await_count == 2
    chat_history_service.get_history.await_count == 2
    assert chat_history_service.clear_history.await_count == 2
    chat_history_service.save_message.assert_any_await("j1", job=job, role="user", content="hello")
    chat_history_service.get_history.assert_any_await("j1", job=job)
    chat_history_service.clear_history.assert_any_await("j1", job=job)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method_name", "kwargs"),
    [
        ("save_chat_message", {"role": "user", "content": "hello"}),
        ("get_chat_history", {}),
        ("clear_chat_history", {}),
    ],
)
async def test_chat_history_methods_reject_unrelated_user(method_name, kwargs):
    chat_history_service = MagicMock()
    chat_history_service.save_message = AsyncMock()
    chat_history_service.get_history = AsyncMock()
    chat_history_service.clear_history = AsyncMock()
    job_service = MagicMock()
    job_service.get_job = AsyncMock(return_value={"id": "j1", "user_id": "owner"})
    workflow = _workflow(chat_history_service=chat_history_service, job_service=job_service)

    with pytest.raises(PermissionError):
        await getattr(workflow, method_name)(
            job_id="j1",
            current_user={"id": "intruder"},
            **kwargs,
        )

    chat_history_service.save_message.assert_not_awaited()
    chat_history_service.get_history.assert_not_awaited()
    chat_history_service.clear_history.assert_not_awaited()


@pytest.mark.asyncio
async def test_reprocess_job_analysis_delegates_to_service_when_authorized(monkeypatch):
    job_service = MagicMock()
    job_service.get_job = AsyncMock(return_value={"id": "j1", "displayname": "Board sync"})
    reprocess_service = MagicMock()
    reprocess_service.reprocess_job_analysis = AsyncMock(
        return_value=JobReprocessResult(200, {"status": "success"})
    )
    prompt_catalog = MagicMock()
    prompt_catalog.require_runtime_template = AsyncMock(return_value={"folder_id": "cat-2"})
    monkeypatch.setattr(
        "backend_app.app.services.jobs.job_analysis_workflow_service.check_job_access",
        lambda job, user, permission: True,
    )
    workflow = _workflow(
        job_service=job_service,
        reprocess_service=reprocess_service,
        prompt_catalog=prompt_catalog,
    )

    result = await workflow.reprocess_job_analysis(
        job_id="j1",
        request=ReprocessRequest(
            instructions="Use the new prompt",
            prompt_category_id="cat-2",
            prompt_subcategory_id="sub-2",
            create_new_job=True,
        ),
        current_user={"id": "u1"},
    )

    assert result == {"status": "success"}
    prompt_catalog.require_runtime_template.assert_awaited_once_with(
        "sub-2", current_user={"id": "u1"}
    )
    reprocess_service.reprocess_job_analysis.assert_awaited_once_with(
        job_id="j1",
        request_payload={
            "instructions": "Use the new prompt",
            "prompt_category_id": "cat-2",
            "prompt_subcategory_id": "sub-2",
            "create_new_job": True,
        },
        job={"id": "j1", "displayname": "Board sync"},
        current_user={"id": "u1"},
        idempotency_key=None,
    )


@pytest.mark.asyncio
async def test_reprocess_job_analysis_returns_json_response_for_non_200(monkeypatch):
    job_service = MagicMock()
    job_service.get_job = AsyncMock(return_value={"id": "j1"})
    reprocess_service = MagicMock()
    reprocess_service.reprocess_job_analysis = AsyncMock(
        return_value=JobReprocessResult(202, {"status": "accepted"})
    )
    monkeypatch.setattr(
        "backend_app.app.services.jobs.job_analysis_workflow_service.check_job_access",
        lambda job, user, permission: True,
    )
    workflow = _workflow(job_service=job_service, reprocess_service=reprocess_service)

    result = await workflow.reprocess_job_analysis(
        job_id="j1",
        request=ReprocessRequest(),
        current_user={"id": "u1"},
    )

    assert isinstance(result, JSONResponse)
    assert result.status_code == 202


@pytest.mark.asyncio
async def test_reprocess_job_analysis_raises_for_missing_or_inaccessible_job(monkeypatch):
    job_service = MagicMock()
    job_service.get_job = AsyncMock(return_value=None)
    workflow = _workflow(job_service=job_service)

    with pytest.raises(ResourceNotFoundError):
        await workflow.reprocess_job_analysis(
            job_id="missing",
            request=ReprocessRequest(),
            current_user={"id": "u1"},
        )

    job_service.get_job = AsyncMock(return_value={"id": "j1"})
    monkeypatch.setattr(
        "backend_app.app.services.jobs.job_analysis_workflow_service.check_job_access",
        lambda job, user, permission: False,
    )
    with pytest.raises(PermissionError):
        await workflow.reprocess_job_analysis(
            job_id="j1",
            request=ReprocessRequest(),
            current_user={"id": "u1"},
        )


@pytest.mark.asyncio
async def test_reprocess_job_analysis_rejects_inaccessible_effective_template(monkeypatch):
    job_service = MagicMock()
    job_service.get_job = AsyncMock(
        return_value={"id": "j1", "prompt_category_id": "cat-1", "prompt_subcategory_id": "restricted"}
    )
    reprocess_service = MagicMock()
    reprocess_service.reprocess_job_analysis = AsyncMock()
    prompt_catalog = MagicMock()
    prompt_catalog.require_runtime_template = AsyncMock(side_effect=PermissionError("Denied"))
    monkeypatch.setattr(
        "backend_app.app.services.jobs.job_analysis_workflow_service.check_job_access",
        lambda job, user, permission: True,
    )
    workflow = _workflow(
        job_service=job_service,
        reprocess_service=reprocess_service,
        prompt_catalog=prompt_catalog,
    )

    with pytest.raises(PermissionError):
        await workflow.reprocess_job_analysis(
            job_id="j1",
            request=ReprocessRequest(),
            current_user={"id": "u1"},
        )

    prompt_catalog.require_runtime_template.assert_awaited_once_with(
        "restricted", current_user={"id": "u1"}
    )
    reprocess_service.reprocess_job_analysis.assert_not_awaited()


@pytest.mark.asyncio
async def test_reprocess_status_requires_job_access_and_matching_operation(monkeypatch):
    job_service = MagicMock()
    job_service.get_job = AsyncMock(return_value={"id": "j1"})
    reprocess_service = MagicMock()
    reprocess_service.get_operation = AsyncMock(
        return_value={"id": "op-1", "job_id": "j1", "status": "running"}
    )
    reprocess_service.operation_result.return_value = JobReprocessResult(
        202,
        {"operation_id": "op-1", "status": "running"},
    )
    monkeypatch.setattr(
        "backend_app.app.services.jobs.job_analysis_workflow_service.check_job_access",
        lambda job, user, permission: True,
    )
    workflow = _workflow(job_service=job_service, reprocess_service=reprocess_service)

    result = await workflow.get_reprocess_operation(
        job_id="j1",
        operation_id="op-1",
        current_user={"id": "u1"},
    )

    assert result == {"operation_id": "op-1", "status": "running"}
    reprocess_service.get_operation.assert_awaited_once_with("op-1")

    reprocess_service.get_operation.return_value = {
        "id": "op-2",
        "job_id": "another-job",
        "status": "running",
    }
    with pytest.raises(ResourceNotFoundError):
        await workflow.get_reprocess_operation(
            job_id="j1",
            operation_id="op-2",
            current_user={"id": "u1"},
        )


@pytest.mark.asyncio
@pytest.mark.parametrize('retry_count', [0, 1])
async def test_completed_partial_job_can_be_reanalysed(monkeypatch, retry_count):
    job = {
        'id': 'j1', 'user_id': 'u1', 'status': 'completed',
        'documents': [
            {'source_id': 'D1', 'status': 'processed'},
            {'source_id': 'D2', 'status': 'processing_failed',
             'processing_retry_count': retry_count,
             'failure': {'retryable': False, 'reason': 'No readable text'}},
        ],
    }
    jobs = MagicMock(get_job=AsyncMock(return_value=job))
    reprocess = MagicMock(reprocess_job_analysis=AsyncMock(
        return_value=JobReprocessResult(200, {'status': 'success'})
    ))
    monkeypatch.setattr(
        'backend_app.app.services.jobs.job_analysis_workflow_service.validate_prompt_template_usage',
        AsyncMock(),
    )
    result = await _workflow(job_service=jobs, reprocess_service=reprocess).reprocess_job_analysis(
        job_id='j1', request=ReprocessRequest(), current_user={'id': 'u1'},
    )
    assert result == {'status': 'success'}
    assert reprocess.reprocess_job_analysis.call_args.kwargs['job']['documents'] == job['documents']


@pytest.mark.asyncio
@pytest.mark.parametrize('status', ['failed', 'error'])
async def test_failed_job_cannot_bypass_recovery_via_reanalysis(status):
    from backend_app.app.core.errors.domain import ValidationError

    jobs = MagicMock(get_job=AsyncMock(return_value={'id': 'j1', 'user_id': 'u1', 'status': status}))
    reprocess = MagicMock(reprocess_job_analysis=AsyncMock())
    with pytest.raises(ValidationError, match='recovery action'):
        await _workflow(job_service=jobs, reprocess_service=reprocess).reprocess_job_analysis(
            job_id='j1', request=ReprocessRequest(), current_user={'id': 'u1'},
        )
    reprocess.reprocess_job_analysis.assert_not_awaited()
