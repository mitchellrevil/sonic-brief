"""Client authentication and context shared by both Azure OpenAI request formats."""

import json
from typing import Any, Callable
from openai import OpenAI
from config import AppConfig
from core.logging import get_logger

logger = get_logger(__name__)
PROVIDER_IMPORT_ERRORS = (ImportError, ModuleNotFoundError)
PROVIDER_SERIALIZE_ERRORS = (TypeError, ValueError)


class AzureOpenAIProvider:
    def __init__(self, config: AppConfig, credential: Any = None) -> None:
        self.config = config
        self.credential = credential
        self.client = self._build_client()

    def _build_client(self) -> OpenAI:
        """Create an OpenAI client configured for Azure OpenAI."""
        endpoint = (self.config.azure_openai_endpoint or "").rstrip("/")
        if not endpoint:
            raise ValueError("Azure OpenAI endpoint is not configured")

        base_url = (
            endpoint if endpoint.endswith("/openai/v1") else f"{endpoint}/openai/v1"
        )

        api_key = getattr(self.config, "azure_openai_api_key", None)
        if api_key:
            logger.info("analysis_provider_auth_selected", auth_method="api_key")
            return OpenAI(base_url=base_url, api_key=api_key)

        credential = self.credential
        if credential is None:
            try:
                from azure.identity import DefaultAzureCredential

                credential = DefaultAzureCredential()
            except PROVIDER_IMPORT_ERRORS as exc:
                raise ValueError(
                    "Managed identity authentication requires azure.identity"
                ) from exc

        logger.info("analysis_provider_auth_selected", auth_method="managed_identity")
        token_provider = self._get_token_provider(credential)
        return OpenAI(base_url=base_url, api_key=token_provider)

    def _get_token_provider(self, credential: Any) -> Callable[[], str]:
        """Get bearer token provider for Azure AD authentication."""
        try:
            from azure.identity import get_bearer_token_provider
        except PROVIDER_IMPORT_ERRORS as exc:
            raise ValueError(
                "get_bearer_token_provider unavailable; azure.identity >= 1.16 required"
            ) from exc

        return get_bearer_token_provider(credential, "https://ai.azure.com/.default")

    def _split_context_payload(self, context: Any) -> tuple[str, str]:
        """Return (instructions_text, context_text) derived from the provided context.

        Args:
            context: Context data (str, dict, or other)

        Returns:
            Tuple of (instructions_text, context_text)
        """
        if context is None:
            return "", ""

        if isinstance(context, str):
            return "", context.strip()

        if isinstance(context, dict):
            instruction_parts: list[str] = []
            context_parts: list[str] = []

            user_prompt = context.get("user_prompt")
            if isinstance(user_prompt, str) and user_prompt.strip():
                instruction_parts.append(f"USER PROMPT:\n{user_prompt.strip()}")

            new_instructions = context.get("instructions")
            if isinstance(new_instructions, str) and new_instructions.strip():
                instruction_parts.append(
                    f"ADDITIONAL INSTRUCTIONS:\n{new_instructions.strip()}"
                )

            session_data = context.get("session_data")
            if session_data is not None:
                try:
                    serialized = json.dumps(session_data, ensure_ascii=False, indent=2)
                except PROVIDER_SERIALIZE_ERRORS:
                    serialized = str(session_data)
                instruction_parts.append("SESSION DATA:\n" + serialized)

            base_prompt = context.get("base_prompt")
            if isinstance(base_prompt, str) and base_prompt.strip():
                context_parts.append(f"BASE PROMPT:\n{base_prompt.strip()}")

            extra_context_keys = {
                key: value
                for key, value in context.items()
                if key
                not in {
                    "user_prompt",
                    "instructions",
                    "session_data",
                    "base_prompt",
                }
            }
            if extra_context_keys:
                try:
                    context_parts.append(
                        "ADDITIONAL CONTEXT:\n"
                        + json.dumps(extra_context_keys, ensure_ascii=False, indent=2)
                    )
                except PROVIDER_SERIALIZE_ERRORS:
                    context_parts.append(
                        "ADDITIONAL CONTEXT:\n" + str(extra_context_keys)
                    )

            instructions_text = "\n\n".join(instruction_parts).strip()
            context_text = "\n\n".join(context_parts).strip()
            return instructions_text, context_text

        return "", str(context).strip()
