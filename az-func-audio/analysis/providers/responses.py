"""
ResponsesProvider: Analysis provider using Azure OpenAI Responses API.

This provider implements the AnalysisProvider Protocol using the Responses API,
which supports advanced features like reasoning.effort and text.verbosity for
compatible models.
"""

from typing import Dict, Any, Optional
from openai import APITimeoutError, APIConnectionError
from openai.types.responses import ResponseInputParam
from analysis.providers.azure_openai import AzureOpenAIProvider
from core.logging import get_logger
from analysis.providers import ModelRequestError
from analysis.providers import ProviderAnalysisRequest

# Timeout for OpenAI API calls: 15 minutes (900 seconds)
OPENAI_TIMEOUT_SECONDS = 900

logger = get_logger(__name__)

PROVIDER_SERIALIZE_ERRORS = (TypeError, ValueError)
PROVIDER_IMPORT_ERRORS = (ImportError, ModuleNotFoundError)


# Base system prompt used for all analysis requests.
BASE_SYSTEM_PROMPT = (
    "You are a professional meeting analyst. Convert the provided meeting transcript into a "
    "well-structured document using Markdown formatting compatible with Microsoft Word. "
    "The user provides additional context about the meeting type or purpose—use it to tailor the report. "
    "Use numbered lists (1., 2., 3.) ONLY for sequential items like decisions or action items. "
    "Never use 0. or start lines with just a period. Indent sub-items with additional - bullets. "
    "EMPHASIS: Use **bold** for key terms and important points. Separate paragraphs and sections with blank lines. "
    "LANGUAGE: Use British English spelling (focussing, analyse, colour, organised). Write professionally but accessibly. "
    "Avoid jargon or explain it briefly. ACCURACY: Do NOT fabricate information. If unclear, mark as [unclear] or "
    "[speaker unidentified]. Preserve quotes exactly. Attribute statements to speakers when identified. "
    "STRUCTURE: Adapt based on context. but (GFM) constructs such as tables, task lists and strikethrough are supported. "
)


class ResponsesProvider(AzureOpenAIProvider):
    """Analysis provider using Azure OpenAI Responses API.

    Implements AnalysisProvider Protocol for Responses API backend.
    Supports reasoning.effort and text.verbosity parameters for compatible models.
    """

    def _build_response_input(
        self, conversation: str, context_text: str
    ) -> ResponseInputParam:
        """Create the response input including the base prompt and user content.

        Args:
            conversation: Conversation text to analyze
            context_text: Additional context text

        Returns:
            ResponseInputParam messages array

        Raises:
            ValueError: If conversation is empty
        """
        if not conversation or not conversation.strip():
            raise ValueError("Conversation text is required for analysis")

        messages: ResponseInputParam = [
            {"role": "system", "content": BASE_SYSTEM_PROMPT}
        ]

        if context_text:
            messages.append({"role": "user", "content": f"CONTEXT:\n{context_text}"})

        messages.append(
            {"role": "user", "content": f"TRANSCRIPT:\n{conversation.strip()}"}
        )
        return messages

    @staticmethod
    def _can_include_sampling_parameters(reasoning_effort: Optional[str]) -> bool:
        return reasoning_effort in (None, "none")

    def build_request(
        self,
        conversation: str,
        context: Any,
        model: str,
        reasoning_effort: Optional[str],
        verbosity: Optional[str],
        max_output_tokens: Optional[int],
        temperature: Optional[float],
        top_p: Optional[float],
    ) -> Dict[str, Any]:
        """Build a Responses API request payload.

        Args:
            conversation: The conversation text to analyze
            context: Additional context for analysis
            model: Model name to use
            reasoning_effort: Reasoning effort level ("none", "low", "medium", "high", "xhigh", "max") or None
            verbosity: Verbosity level ("auto", "low", "medium", "high", "detailed") or None
            max_output_tokens: Maximum output tokens or None
            temperature: Sampling temperature (0.0-2.0) or None
                        NOTE: For gpt-5.4, only supported when reasoning_effort is "none"
            top_p: Nucleus sampling parameter (0.0-1.0) or None

        Returns:
            Request payload dict with keys: model, input, reasoning (optional),
            instructions (optional), text (optional), max_output_tokens (optional),
            temperature (optional), top_p (optional)
        """
        instructions_text, context_text = self._split_context_payload(context)
        input_messages = self._build_response_input(conversation, context_text)

        request_kwargs = {
            "model": model,
            "input": input_messages,
        }

        if reasoning_effort is not None and not model.startswith("gpt-4"):
            # API expects reasoning as an object with "effort" key
            request_kwargs["reasoning"] = {"effort": reasoning_effort}
            logger.info(
                "responses_reasoning_enabled", reasoning_effort=reasoning_effort
            )

        if verbosity is not None and not model.startswith("gpt-4"):
            # API expects text as an object with "verbosity" key
            request_kwargs["text"] = {"verbosity": verbosity}
            logger.info("responses_verbosity_enabled", verbosity=verbosity)

        # Apply max_output_tokens if provided
        if max_output_tokens is not None:
            request_kwargs["max_output_tokens"] = max_output_tokens
            logger.info(
                "responses_max_output_tokens_set", max_output_tokens=max_output_tokens
            )

        if temperature is not None and self._can_include_sampling_parameters(
            reasoning_effort
        ):
            request_kwargs["temperature"] = temperature
            logger.info("responses_temperature_set", temperature=temperature)

        if top_p is not None and self._can_include_sampling_parameters(
            reasoning_effort
        ):
            request_kwargs["top_p"] = top_p
            logger.info("responses_top_p_set", top_p=top_p)

        # Only add instructions if we have non-empty text
        if instructions_text and instructions_text.strip():
            request_kwargs["instructions"] = instructions_text

        logger.debug(
            "responses_request_built",
            request_keys=list(request_kwargs.keys()),
        )
        return request_kwargs

    def analyze(self, request: ProviderAnalysisRequest) -> str:
        """Analyze conversation using Responses API.

        High-level method that builds request, calls API, and parses response.

        Args:
            conversation: The conversation text to analyze
            context: Additional context for analysis
            model: Model name to use
            reasoning_effort: Reasoning effort level ("none", "low", "medium", "high", "xhigh", "max") or None
            verbosity: Verbosity level ("auto", "low", "medium", "high", "detailed") or None
            max_output_tokens: Maximum output tokens or None
            temperature: Sampling temperature (0.0-2.0) or None
                        NOTE: For gpt-5.4, temperature is only supported when
                        reasoning_effort is "none". Using temperature with other reasoning
                        levels will result in a 400 error.
            max_tokens: Not used by Responses API (Chat Completions only)
            top_p: Nucleus sampling parameter (0.0-1.0) or None

        Returns:
            Extracted analysis text

        Raises:
            ModelRequestError: If API call fails due to timeout or connection error
        """
        from analysis.model_options import provider_request_options

        model = request.deployment
        request_kwargs = self.build_request(
            request.conversation,
            request.context,
            model,
            None,
            None,
            None,
            None,
            None,
        )
        request_kwargs.update(provider_request_options(request.parameters, "responses"))
        logger.info(
            "responses_api_call_started",
            model=model,
            timeout_seconds=OPENAI_TIMEOUT_SECONDS,
        )

        try:
            response = self.client.responses.create(
                **request_kwargs, timeout=OPENAI_TIMEOUT_SECONDS
            )
            return response.output_text
        except APITimeoutError as e:
            error_msg = f"Analysis timeout: OpenAI API call exceeded {OPENAI_TIMEOUT_SECONDS // 60} minute limit"
            logger.error(
                "responses_api_timeout",
                message=error_msg,
                model=model,
                timeout_seconds=OPENAI_TIMEOUT_SECONDS,
            )
            raise ModelRequestError(error_msg) from e
        except APIConnectionError as e:
            error_msg = f"API connection failed: Unable to connect to OpenAI endpoint"
            logger.error(
                "responses_api_connection_failed",
                message=error_msg,
                model=model,
                error=str(e),
            )
            raise ModelRequestError(error_msg) from e

    def supports_reasoning(self) -> bool:
        """Check if this provider supports reasoning parameters.

        Returns:
            True (Responses API supports reasoning.effort)
        """
        return True

    def supports_verbosity(self) -> bool:
        """Check if this provider supports verbosity parameters.

        Returns:
            True (Responses API supports text.verbosity)
        """
        return True
