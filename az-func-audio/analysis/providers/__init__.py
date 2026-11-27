from dataclasses import dataclass, field
from typing import Any, Dict, Protocol, runtime_checkable


class ModelRequestError(Exception):
    """The selected model could not produce an analysis."""


@dataclass(frozen=True)
class ProviderAnalysisRequest:
    """Provider-neutral, catalog-resolved analysis request."""

    conversation: str
    context: Any
    deployment: str
    parameters: Dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class AnalysisProvider(Protocol):
    """Minimal interface implemented by analysis backends."""

    def analyze(self, request: ProviderAnalysisRequest) -> str:
        """Analyze one validated request."""
        ...
