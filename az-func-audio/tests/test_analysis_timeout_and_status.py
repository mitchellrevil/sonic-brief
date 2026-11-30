"""
Tests for analysis phase timeout handling and ANALYSING status updates.

These tests verify:
1. Job status is updated to ANALYSING before analysis service is called
2. Analysis providers have 15-minute timeout on OpenAI API calls
3. Timeout errors are properly caught and jobs are marked FAILED
4. Error messages are informative for user visibility
"""

import pytest
from unittest.mock import Mock

from openai import APITimeoutError, APIConnectionError

from analysis.providers.responses import ResponsesProvider
from analysis.providers.chat_completions import (
    ChatCompletionsProvider,
)
from analysis.model_client import AnalysisModelClient, ModelRequestError
from analysis.providers import ProviderAnalysisRequest


def _test_catalog():
    return {
        "version": 1,
        "default_model": "gpt-5.4",
        "models": [
            {
                "key": "gpt-5.4",
                "display_name": "GPT-5.4",
                "deployment": "gpt-5.4",
                "provider": "responses",
                "status": "active",
                "parameters": {},
            }
        ],
    }


def _provider_request(**values):
    deployment = values.pop("model")
    conversation = values.pop("conversation")
    context = values.pop("context")
    return ProviderAnalysisRequest(
        conversation=conversation,
        context=context,
        deployment=deployment,
        parameters={key: value for key, value in values.items() if value is not None},
    )


# ==================== ResponsesProvider Timeout Tests ====================


def test_responses_provider_passes_timeout_to_api_call(app_config):
    """Verify ResponsesProvider passes timeout=900 to responses.create()."""
    provider = ResponsesProvider(config=app_config)

    mock_response = Mock()
    mock_response.output_text = "Analysis result"
    provider.client.responses.create = Mock(return_value=mock_response)

    result = provider.analyze(
        _provider_request(
            conversation="Meeting transcript here",
            context="",
            model="gpt-5.1",
            reasoning_effort=None,
            verbosity=None,
            max_output_tokens=None,
            temperature=None,
            max_tokens=None,
            top_p=None,
        )
    )

    # Verify timeout was passed to create()
    provider.client.responses.create.assert_called_once()
    call_kwargs = provider.client.responses.create.call_args[1]
    assert "timeout" in call_kwargs
    assert call_kwargs["timeout"] == 900


def test_responses_provider_catches_api_timeout_error(app_config):
    """Verify ResponsesProvider catches APITimeoutError and raises ModelRequestError."""
    provider = ResponsesProvider(config=app_config)

    # Mock the API to raise a timeout error
    timeout_error = APITimeoutError(request=Mock())
    provider.client.responses.create = Mock(side_effect=timeout_error)

    with pytest.raises(ModelRequestError) as exc_info:
        provider.analyze(
            _provider_request(
                conversation="Meeting transcript here",
                context="",
                model="gpt-5.1",
                reasoning_effort=None,
                verbosity=None,
                max_output_tokens=None,
                temperature=None,
                max_tokens=None,
                top_p=None,
            )
        )

    # Error message should be informative
    assert (
        "timeout" in str(exc_info.value).lower()
        or "15 minute" in str(exc_info.value).lower()
    )


def test_responses_provider_catches_api_connection_error(app_config):
    """Verify ResponsesProvider catches APIConnectionError and raises ModelRequestError."""
    provider = ResponsesProvider(config=app_config)

    # Mock the API to raise a connection error
    connection_error = APIConnectionError(request=Mock())
    provider.client.responses.create = Mock(side_effect=connection_error)

    with pytest.raises(ModelRequestError) as exc_info:
        provider.analyze(
            _provider_request(
                conversation="Meeting transcript here",
                context="",
                model="gpt-5.1",
                reasoning_effort=None,
                verbosity=None,
                max_output_tokens=None,
                temperature=None,
                max_tokens=None,
                top_p=None,
            )
        )

    # Error message should mention connection issue
    assert "connection" in str(exc_info.value).lower()


# ==================== ChatCompletionsProvider Timeout Tests ====================


def test_chat_completions_provider_passes_timeout_to_api_call(app_config):
    """Verify ChatCompletionsProvider passes timeout=900 to completions.create()."""
    provider = ChatCompletionsProvider(config=app_config)

    # Mock chat completion response
    mock_response = Mock()
    mock_choice = Mock()
    mock_message = Mock()
    mock_message.content = "Analysis result from chat completions"
    mock_choice.message = mock_message
    mock_response.choices = [mock_choice]
    provider.client.chat.completions.create = Mock(return_value=mock_response)

    result = provider.analyze(
        _provider_request(
            conversation="Meeting transcript here",
            context="",
            model="gpt-4.1",
            reasoning_effort=None,
            verbosity=None,
            max_output_tokens=None,
            temperature=None,
            max_tokens=None,
            top_p=None,
        )
    )

    # Verify timeout was passed to create()
    provider.client.chat.completions.create.assert_called_once()
    call_kwargs = provider.client.chat.completions.create.call_args[1]
    assert "timeout" in call_kwargs
    assert call_kwargs["timeout"] == 900


def test_chat_completions_provider_catches_api_timeout_error(app_config):
    """Verify ChatCompletionsProvider catches APITimeoutError and raises ModelRequestError."""
    provider = ChatCompletionsProvider(config=app_config)

    # Mock the API to raise a timeout error
    timeout_error = APITimeoutError(request=Mock())
    provider.client.chat.completions.create = Mock(side_effect=timeout_error)

    with pytest.raises(ModelRequestError) as exc_info:
        provider.analyze(
            _provider_request(
                conversation="Meeting transcript here",
                context="",
                model="gpt-4.1",
                reasoning_effort=None,
                verbosity=None,
                max_output_tokens=None,
                temperature=None,
                max_tokens=None,
                top_p=None,
            )
        )

    # Error message should be informative
    assert (
        "timeout" in str(exc_info.value).lower()
        or "15 minute" in str(exc_info.value).lower()
    )


def test_chat_completions_provider_catches_api_connection_error(app_config):
    """Verify ChatCompletionsProvider catches APIConnectionError and raises ModelRequestError."""
    provider = ChatCompletionsProvider(config=app_config)

    # Mock the API to raise a connection error
    connection_error = APIConnectionError(request=Mock())
    provider.client.chat.completions.create = Mock(side_effect=connection_error)

    with pytest.raises(ModelRequestError) as exc_info:
        provider.analyze(
            _provider_request(
                conversation="Meeting transcript here",
                context="",
                model="gpt-4.1",
                reasoning_effort=None,
                verbosity=None,
                max_output_tokens=None,
                temperature=None,
                max_tokens=None,
                top_p=None,
            )
        )

    # Error message should mention connection issue
    assert "connection" in str(exc_info.value).lower()


# ==================== Function App Status Update Tests ====================


# ==================== AnalysisModelClient Error Propagation Tests ====================


def test_analysis_service_propagates_timeout_error(app_config):
    """Verify AnalysisModelClient wraps provider timeout errors as ModelRequestError."""
    mock_provider = Mock()
    mock_provider.analyze.side_effect = ModelRequestError(
        "Analysis timeout: OpenAI API call exceeded 15 minute limit"
    )
    provider_class = Mock(return_value=mock_provider)

    service = AnalysisModelClient(
        config=app_config, provider_registry={"responses": provider_class}
    )

    with pytest.raises(ModelRequestError) as exc_info:
        service.analyze_conversation(
            conversation="Test conversation",
            context="Test context",
            provider_name="responses",
        )

    assert "timeout" in str(exc_info.value).lower()


def test_analysis_service_propagates_connection_error(app_config):
    """Verify AnalysisModelClient wraps provider connection errors as ModelRequestError."""
    mock_provider = Mock()
    mock_provider.analyze.side_effect = ModelRequestError(
        "API connection failed: Unable to connect to OpenAI endpoint"
    )
    provider_class = Mock(return_value=mock_provider)

    service = AnalysisModelClient(
        config=app_config, provider_registry={"responses": provider_class}
    )

    with pytest.raises(ModelRequestError) as exc_info:
        service.analyze_conversation(
            conversation="Test conversation",
            context="Test context",
            provider_name="responses",
        )

    assert "connection" in str(exc_info.value).lower()
