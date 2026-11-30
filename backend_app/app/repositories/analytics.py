from __future__ import annotations

from inspect import isawaitable
from typing import Any, Dict, List, Optional, Set

from azure.core.exceptions import AzureError
from azure.cosmos.exceptions import CosmosHttpResponseError, CosmosResourceNotFoundError

from ..core.cosmos import CosmosService
from .prompts import ACTIVE_FOLDER_TYPE, DELETED_FOLDER_TYPE


def _container_is_available(cosmos_service: CosmosService, container_name: str) -> bool:
    try:
        container = cosmos_service.get_container(container_name)
    except RuntimeError:
        return hasattr(cosmos_service, "get_container")
    except (AzureError, CosmosHttpResponseError, TypeError, ValueError):
        return False

    if isawaitable(container):
        close = getattr(container, "close", None)
        if callable(close):
            close()
        return True

    return container is not None


class AnalyticsReadRepository:
    """Cosmos reads for persisted analytics records."""

    def __init__(self, cosmos_service: CosmosService):
        self.cosmos = cosmos_service

    @property
    def container(self):
        return self.cosmos.get_container("analytics")

    def is_available(self) -> bool:
        return _container_is_available(self.cosmos, "analytics")

    def query_items(
        self,
        *,
        query: str,
        parameters: Optional[List[Dict[str, Any]]] = None,
        **kwargs: Any,
    ):
        return self.container.query_items(query=query, parameters=parameters, **kwargs)

    async def _collect_query(
        self,
        *,
        query: str,
        parameters: Optional[List[Dict[str, Any]]] = None,
        **kwargs: Any,
    ) -> List[Dict[str, Any]]:
        iterator = self.query_items(query=query, parameters=parameters, **kwargs)
        if isawaitable(iterator):
            iterator = await iterator
        return [item async for item in iterator]

    async def get_latest_transcription_timestamp(self) -> Optional[str]:
        query = (
            "SELECT TOP 1 c.id, c.timestamp, c.created_at FROM c "
            "WHERE c.type = @type ORDER BY c.timestamp DESC"
        )
        parameters = [{"name": "@type", "value": "transcription_analytics"}]
        items = await self._collect_query(
            query=query,
            parameters=parameters,
            partition_key="transcription_analytics",
        )
        if not items:
            return None
        latest_item = items[0]
        return latest_item.get("timestamp") or latest_item.get("created_at")

    async def list_user_transcription_records(
        self,
        *,
        user_id: str,
        start_time_iso: str,
        end_time_iso: str,
    ) -> List[Dict[str, Any]]:
        query = (
            "SELECT * FROM c "
            "WHERE c.type = 'transcription_analytics' "
            "AND c.user_id = @user_id "
            "AND c.timestamp >= @start_time AND c.timestamp <= @end_time"
        )
        parameters = [
            {"name": "@user_id", "value": user_id},
            {"name": "@start_time", "value": start_time_iso},
            {"name": "@end_time", "value": end_time_iso},
        ]
        return await self._collect_query(query=query, parameters=parameters)

    async def list_user_duration_records(
        self,
        *,
        user_id: str,
        start_time_iso: str,
        end_time_iso: str,
    ) -> List[Dict[str, Any]]:
        query = (
            "SELECT * "
            "FROM c WHERE c.user_id = @user_id AND c.timestamp >= @start_date AND c.timestamp <= @end_date AND c.type = 'transcription_analytics' "
            "AND (IS_DEFINED(c.audio_duration_minutes) OR IS_DEFINED(c.audio_duration_seconds))"
        )
        parameters = [
            {"name": "@user_id", "value": user_id},
            {"name": "@start_date", "value": start_time_iso},
            {"name": "@end_date", "value": end_time_iso},
        ]
        return await self._collect_query(query=query, parameters=parameters)

    def _user_analytics_window_filter(self) -> str:
        return (
            "((IS_DEFINED(c.timestamp) AND c.timestamp >= @start_time AND c.timestamp <= @end_time) "
            "OR (IS_DEFINED(c.created_at) AND c.created_at >= @start_time AND c.created_at <= @end_time))"
        )

    def _user_analytics_window_parameters(
        self,
        *,
        user_id: str,
        start_time_iso: str,
        end_time_iso: str,
    ) -> List[Dict[str, Any]]:
        return [
            {"name": "@user_id", "value": user_id},
            {"name": "@start_time", "value": start_time_iso},
            {"name": "@end_time", "value": end_time_iso},
        ]

    async def count_user_analytics_records(
        self,
        *,
        user_id: str,
        start_time_iso: str,
        end_time_iso: str,
    ) -> int:
        query = (
            "SELECT VALUE COUNT(1) FROM c WHERE c.user_id = @user_id AND "
            + self._user_analytics_window_filter()
        )
        items = await self._collect_query(
            query=query,
            parameters=self._user_analytics_window_parameters(
                user_id=user_id,
                start_time_iso=start_time_iso,
                end_time_iso=end_time_iso,
            ),
        )
        return int(items[0]) if items else 0

    async def list_user_analytics_records(
        self,
        *,
        user_id: str,
        start_time_iso: str,
        end_time_iso: str,
    ) -> List[Dict[str, Any]]:
        query = (
            "SELECT * FROM c WHERE c.user_id = @user_id AND "
            + self._user_analytics_window_filter()
        )
        return await self._collect_query(
            query=query,
            parameters=self._user_analytics_window_parameters(
                user_id=user_id,
                start_time_iso=start_time_iso,
                end_time_iso=end_time_iso,
            ),
        )

    async def list_system_analytics_records(
        self,
        *,
        start_time_iso: str,
        end_time_iso: str,
        prompt_category_ids: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        query = (
            "SELECT * FROM c WHERE "
            "((IS_DEFINED(c.timestamp) AND c.timestamp >= @start AND c.timestamp <= @end) "
            "OR (IS_DEFINED(c.created_at) AND c.created_at >= @start AND c.created_at <= @end))"
        )
        parameters = [
            {"name": "@start", "value": start_time_iso},
            {"name": "@end", "value": end_time_iso},
        ]

        if prompt_category_ids is not None:
            if prompt_category_ids:
                placeholders: List[str] = []
                for index, category_id in enumerate(sorted(prompt_category_ids)):
                    param = f"@prompt_category_{index}"
                    placeholders.append(param)
                    parameters.append({"name": param, "value": category_id})
                query += f" AND c.prompt_category_id IN ({', '.join(placeholders)})"
            else:
                query += " AND false"

        # These reports consume the entire window. Larger transport pages reduce
        # round trips without limiting the result count or changing API pagination.
        return await self._collect_query(query=query, parameters=parameters, max_item_count=1000)

    async def list_prompt_usage_records(
        self,
        *,
        start_time_iso: str,
        end_time_iso: str,
        prompt_category_ids: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        if prompt_category_ids == []:
            return []

        query = (
            "SELECT * FROM c WHERE "
            "((IS_DEFINED(c.timestamp) AND c.timestamp >= @start_time AND c.timestamp <= @end_time) "
            "OR (IS_DEFINED(c.created_at) AND c.created_at >= @start_time AND c.created_at <= @end_time)) "
            "AND IS_DEFINED(c.prompt_subcategory_id)"
        )
        parameters = [
            {"name": "@start_time", "value": start_time_iso},
            {"name": "@end_time", "value": end_time_iso},
        ]

        if prompt_category_ids is not None:
            placeholders: List[str] = []
            for index, category_id in enumerate(sorted(prompt_category_ids)):
                param = f"@prompt_category_{index}"
                placeholders.append(param)
                parameters.append({"name": param, "value": category_id})
            query += f" AND c.prompt_category_id IN ({', '.join(placeholders)})"

        return await self._collect_query(query=query, parameters=parameters)

    async def list_recent_jobs(
        self,
        *,
        limit: int,
        prompt_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        query = """
                SELECT * FROM c 
                WHERE c.type = 'job'
                AND (NOT IS_DEFINED(c.deleted) OR c.deleted = false)
            """
        parameters: List[Dict[str, Any]] = []
        if prompt_id:
            query += " AND c.prompt_id = @prompt_id"
            parameters.append({"name": "@prompt_id", "value": prompt_id})
        query += " ORDER BY c.created_at DESC OFFSET @offset LIMIT @limit"
        parameters.extend([
            {"name": "@offset", "value": 0},
            {"name": "@limit", "value": int(limit)},
        ])
        return await self._collect_query(query=query, parameters=parameters)


class AnalyticsEventRepository:
    """Cosmos mutations for persisted analytics events."""

    def __init__(self, cosmos_service: CosmosService):
        self.cosmos = cosmos_service

    @property
    def container(self):
        return self.cosmos.get_container("analytics")

    def is_available(self) -> bool:
        return _container_is_available(self.cosmos, "analytics")

    async def create_record(self, record: Dict[str, Any]) -> Dict[str, Any]:
        return await self.container.create_item(body=record)




class AnalyticsAuditRepository:
    """Cosmos reads for audit records used by analytics views."""

    def __init__(self, cosmos_service: CosmosService):
        self.cosmos = cosmos_service

    @property
    def container(self):
        return self.cosmos.get_container("audit_logs")

    def is_available(self) -> bool:
        return _container_is_available(self.cosmos, "audit_logs")

    def query_items(
        self,
        *,
        query: str,
        parameters: Optional[List[Dict[str, Any]]] = None,
    ):
        return self.container.query_items(query=query, parameters=parameters)

    async def _collect_query(
        self,
        *,
        query: str,
        parameters: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        iterator = self.query_items(query=query, parameters=parameters)
        if isawaitable(iterator):
            iterator = await iterator
        return [item async for item in iterator]

    async def list_user_audit_logs(
        self,
        *,
        user_id: str,
        cutoff_time_iso: str,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        query = (
            "SELECT * FROM c WHERE c.type = 'audit' AND c.user_id = @user_id "
            "AND c.timestamp >= @cutoff_time ORDER BY c.timestamp DESC OFFSET 0 LIMIT @limit"
        )
        parameters = [
            {"name": "@user_id", "value": user_id},
            {"name": "@cutoff_time", "value": cutoff_time_iso},
            {"name": "@limit", "value": int(limit)},
        ]
        return await self._collect_query(query=query, parameters=parameters)


class AnalyticsPromptRepository:
    """Cosmos reads for prompt metadata needed by analytics summaries."""

    def __init__(self, cosmos_service: CosmosService):
        self.cosmos = cosmos_service

    @property
    def container(self):
        return self.cosmos.get_container("prompts")

    def is_available(self) -> bool:
        return _container_is_available(self.cosmos, "prompts")

    def query_items(
        self,
        *,
        query: str,
        parameters: Optional[List[Dict[str, Any]]] = None,
    ):
        return self.container.query_items(query=query, parameters=parameters)

    async def get_category_names(self, category_ids: List[str]) -> Dict[str, str]:
        """Resolve live and archived names without one round trip per category."""
        category_names: Dict[str, str] = {}
        unique_ids = [category_id for category_id in dict.fromkeys(category_ids) if category_id]
        # Bound query size for long historical windows, without truncating IDs.
        for start in range(0, len(unique_ids), 100):
            batch = unique_ids[start:start + 100]
            parameters = [{"name": f"@id_{index}", "value": category_id}
                          for index, category_id in enumerate(batch)]
            placeholders = ", ".join(parameter["name"] for parameter in parameters)
            query = f"SELECT c.id, c.name FROM c WHERE c.id IN ({placeholders})"
            iterator = self.query_items(query=query, parameters=parameters)
            if isawaitable(iterator):
                iterator = await iterator
            async for item in iterator:
                category_id = item["id"]
                category_names.setdefault(category_id, item.get("name", category_id))
        return category_names

    async def list_category_ids_for_business_units(self, business_unit_ids: List[str]) -> List[str]:
        """Return categories owned by, or descended from, the requested units.

        Older category records can inherit their business-unit ownership through
        ``parent_category_id`` without carrying a denormalised
        ``business_unit_id`` themselves. Analytics must resolve that hierarchy
        in the same way as prompt access does, otherwise retained analytics
        records for those categories become invisible to scoped views/exports.
        """
        unique_business_unit_ids = [bu_id for bu_id in dict.fromkeys(business_unit_ids) if bu_id]
        if not unique_business_unit_ids:
            return []

        query = (
            "SELECT c.id, c.business_unit_id, c.parent_category_id FROM c "
            f"WHERE c.type IN ('{ACTIVE_FOLDER_TYPE}', '{DELETED_FOLDER_TYPE}')"
        )
        iterator = self.query_items(query=query, parameters=None)
        if isawaitable(iterator):
            iterator = await iterator

        categories: Dict[str, Dict[str, Any]] = {}
        async for item in iterator:
            category_id = item.get("id") if isinstance(item, dict) else None
            if category_id:
                categories[str(category_id)] = item

        business_unit_id_set = set(unique_business_unit_ids)
        category_ids: List[str] = []
        for category_id, category in categories.items():
            current_id: Optional[str] = category_id
            visited_ids: Set[str] = set()
            while current_id and current_id not in visited_ids:
                visited_ids.add(current_id)
                if current_id in business_unit_id_set:
                    category_ids.append(category_id)
                    break

                current = categories.get(current_id)
                if not current:
                    break
                if current.get("business_unit_id") in business_unit_id_set:
                    category_ids.append(category_id)
                    break
                parent_id = current.get("parent_category_id")
                current_id = str(parent_id) if parent_id else None

        return category_ids


class AnalyticsPromptExportRepository:
    """Cosmos reads for prompt metadata needed by export reports."""

    def __init__(self, cosmos_service: CosmosService):
        self.cosmos = cosmos_service

    @property
    def container(self):
        return self.cosmos.get_container("voice_prompts")

    def is_available(self) -> bool:
        return _container_is_available(self.cosmos, "voice_prompts")

    def query_items(
        self,
        *,
        query: str,
        parameters: Optional[List[Dict[str, Any]]] = None,
    ):
        return self.container.query_items(query=query, parameters=parameters)

    async def _collect_query(
        self,
        *,
        query: str,
        parameters: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        iterator = self.query_items(query=query, parameters=parameters)
        if isawaitable(iterator):
            iterator = await iterator
        return [item async for item in iterator]

    async def get_subcategory_name_map(self) -> Dict[str, str]:
        items = await self._collect_query(
            query="SELECT c.id, c.name FROM c WHERE IS_DEFINED(c.name)",
            parameters=[],
        )
        return {
            item["id"]: item["name"]
            for item in items
            if item.get("id") and item.get("name")
        }


class AnalyticsUserCountRepository:
    """Cosmos reads for user counts needed by system analytics."""

    def __init__(self, cosmos_service: CosmosService):
        self.cosmos = cosmos_service

    @property
    def container(self):
        return self.cosmos.get_container("auth")

    def is_available(self) -> bool:
        return _container_is_available(self.cosmos, "auth")

    def query_items(
        self,
        *,
        query: str,
        parameters: Optional[List[Dict[str, Any]]] = None,
    ):
        return self.container.query_items(query=query, parameters=parameters)

    async def _collect_query(
        self,
        *,
        query: str,
        parameters: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Any]:
        iterator = self.query_items(query=query, parameters=parameters)
        if isawaitable(iterator):
            iterator = await iterator
        return [item async for item in iterator]

    async def count_users(self, business_unit_ids: Optional[List[str]] = None) -> int:
        if business_unit_ids:
            if len(business_unit_ids) == 1:
                query = "SELECT VALUE COUNT(1) FROM c WHERE ARRAY_CONTAINS(c.business_unit_ids, @bu_id)"
                parameters = [{"name": "@bu_id", "value": business_unit_ids[0]}]
            else:
                placeholders = []
                parameters = []
                for index, business_unit_id in enumerate(business_unit_ids):
                    param = f"@bu_{index}"
                    placeholders.append(f"ARRAY_CONTAINS(c.business_unit_ids, {param})")
                    parameters.append({"name": param, "value": business_unit_id})
                query = f"SELECT VALUE COUNT(1) FROM c WHERE ({' OR '.join(placeholders)})"
        else:
            query = "SELECT VALUE COUNT(1) FROM c"
            parameters = None

        items = await self._collect_query(query=query, parameters=parameters)
        return int(items[0]) if items else 0
