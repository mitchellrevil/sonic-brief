"""
ChatCompletionsProvider: Analysis provider using Azure OpenAI Chat Completions API.

This provider implements the AnalysisProvider Protocol using the Chat Completions API,
which is a standard conversational API that does NOT support reasoning or verbosity parameters.
"""

from typing import Dict, Any, Optional, List
from openai import APITimeoutError, APIConnectionError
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
    "STRUCTURE: Adapt based on context."
)


class ChatCompletionsProvider(AzureOpenAIProvider):
    """Analysis provider using Azure OpenAI Chat Completions API.

    Implements AnalysisProvider Protocol for Chat Completions API backend.
    Does NOT support reasoning.effort or text.verbosity parameters.
    """

    def _build_messages(
        self, conversation: str, instructions_text: str, context_text: str
    ) -> List[Dict[str, str]]:
        """Build messages array for Chat Completions API.

        Args:
            conversation: Conversation text to analyze
            instructions_text: Instructions extracted from context
            context_text: Context text extracted from context

        Returns:
            List of message dicts with role and content

        Raises:
            ValueError: If conversation is empty
        """
        if not conversation or not conversation.strip():
            raise ValueError("Conversation text is required for analysis")

        messages: List[Dict[str, str]] = [
            {"role": "system", "content": BASE_SYSTEM_PROMPT}
        ]

        # Add instructions and context as user messages
        if instructions_text:
            messages.append({"role": "user", "content": instructions_text})

        if context_text:
            messages.append({"role": "user", "content": f"CONTEXT:\n{context_text}"})

        # Add transcript as final user message
        messages.append(
            {"role": "user", "content": f"TRANSCRIPT:\n{conversation.strip()}"}
        )

        return messages

    def build_request(
        self,
        conversation: str,
        context: Any,
        model: str,
        reasoning_effort: Optional[str],
        verbosity: Optional[str],
        max_output_tokens: Optional[int],
        temperature: Optional[float],
        max_tokens: Optional[int],
        top_p: Optional[float],
    ) -> Dict[str, Any]:
        """Build a Chat Completions API request payload.

        Args:
            conversation: The conversation text to analyze
            context: Additional context for analysis
            model: Model name to use
            reasoning_effort: Reasoning effort (IGNORED - not supported by Chat Completions)
            verbosity: Verbosity level (IGNORED - not supported by Chat Completions)
            max_output_tokens: Not used (Chat Completions uses max_tokens instead)
            temperature: Sampling temperature (0.0-2.0), defaults to 0.7
            max_tokens: Maximum tokens to generate, defaults to 4000
            top_p: Nucleus sampling parameter (0.0-1.0), defaults to None

        Returns:
            Request payload dict with keys: model, messages, temperature, max_tokens, top_p (optional)
        """
        instructions_text, context_text = self._split_context_payload(context)
        messages = self._build_messages(conversation, instructions_text, context_text)

        # Chat Completions API does NOT support Responses API parameters
        if reasoning_effort is not None:
            logger.debug(
                "chat_completions_reasoning_ignored",
                reasoning_effort=reasoning_effort,
            )
        if verbosity is not None:
            logger.debug(
                "chat_completions_verbosity_ignored",
                verbosity=verbosity,
            )
        if max_output_tokens is not None:
            logger.debug(
                "chat_completions_max_output_tokens_ignored",
                max_output_tokens=max_output_tokens,
            )

        request_kwargs = {
            "model": model,
            "messages": messages,
        }

        # Only add optional parameters if provided
        if temperature is not None:
            request_kwargs["temperature"] = temperature
            logger.info("chat_completions_temperature_set", temperature=temperature)

        if max_tokens is not None:
            request_kwargs["max_tokens"] = max_tokens
            logger.info("chat_completions_max_tokens_set", max_tokens=max_tokens)

        if top_p is not None:
            request_kwargs["top_p"] = top_p
            logger.info("chat_completions_top_p_set", top_p=top_p)

        logger.debug(
            "chat_completions_request_built",
            request_keys=list(request_kwargs.keys()),
        )
        return request_kwargs

    def analyze(self, request: ProviderAnalysisRequest) -> str:
        """Analyze conversation using Chat Completions API.

        High-level method that builds request, calls API, and parses response.

        Args:
            conversation: The conversation text to analyze
            context: Additional context for analysis
            model: Model name to use
            reasoning_effort: Not used by Chat Completions (Responses API only)
            verbosity: Not used by Chat Completions (Responses API only)
            max_output_tokens: Not used by Chat Completions (Responses API only)
            temperature: Sampling temperature (0.0-2.0)
            max_tokens: Maximum tokens to generate
            top_p: Nucleus sampling parameter (0.0-1.0)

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
            None,
        )
        request_kwargs.update(
            provider_request_options(request.parameters, "chat_completions")
        )
        logger.info(
            "chat_completions_api_call_started",
            model=model,
            timeout_seconds=OPENAI_TIMEOUT_SECONDS,
        )

        try:
            response = self.client.chat.completions.create(
                **request_kwargs, timeout=OPENAI_TIMEOUT_SECONDS
            )
            return self.parse_response(response)
        except APITimeoutError as e:
            error_msg = f"Analysis timeout: OpenAI API call exceeded {OPENAI_TIMEOUT_SECONDS // 60} minute limit"
            logger.error(
                "chat_completions_api_timeout",
                message=error_msg,
                model=model,
                timeout_seconds=OPENAI_TIMEOUT_SECONDS,
            )
            raise ModelRequestError(error_msg) from e
        except APIConnectionError as e:
            error_msg = f"API connection failed: Unable to connect to OpenAI endpoint"
            logger.error(
                "chat_completions_api_connection_failed",
                message=error_msg,
                model=model,
                error=str(e),
            )
            raise ModelRequestError(error_msg) from e

    def parse_response(self, response: Any) -> str:
        """Parse Chat Completions API response and extract analysis text.

        Args:
            response: Raw API response from Chat Completions API

        Returns:
            Extracted analysis text

        Raises:
            ValueError: If response is missing content
        """
        # Extract text from response.choices[0].message.content
        if not hasattr(response, "choices") or not response.choices:
            logger.error("openai_response_choices_missing", response=str(response))
            raise ValueError("Missing choices in response from OpenAI")

        first_choice = response.choices[0]
        if not hasattr(first_choice, "message") or not hasattr(
            first_choice.message, "content"
        ):
            logger.error(
                "openai_response_message_content_missing", response=str(response)
            )
            raise ValueError("Missing message content in response from OpenAI")

        analysis_text = first_choice.message.content
        if not analysis_text or not analysis_text.strip():
            logger.error(
                "openai_response_message_content_empty", response=str(response)
            )
            raise ValueError("Empty message content in response from OpenAI")

        return analysis_text

    def supports_reasoning(self) -> bool:
        """Check if this provider supports reasoning parameters.

        Returns:
            False (Chat Completions API does NOT support reasoning.effort)
        """
        return False

    def supports_verbosity(self) -> bool:
        """Check if this provider supports verbosity parameters.

        Returns:
            False (Chat Completions API does NOT support text.verbosity)
        """
        return False
