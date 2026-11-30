from __future__ import annotations

from ..core.cosmos import CosmosService


class SystemHealthRepository:
    """Persistence probes used by system health monitoring."""

    def __init__(self, cosmos_service: CosmosService):
        self.cosmos = cosmos_service

    async def probe_auth_container(self) -> None:
        # Reading metadata avoids cross-partition TOP query-plan fallback.
        await self.cosmos.get_container("auth").read()
