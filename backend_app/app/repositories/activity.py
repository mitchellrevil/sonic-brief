"""Read materialized Cosmos activity. No monitoring queries on dashboard requests."""

from datetime import UTC, datetime

from azure.cosmos.exceptions import CosmosResourceNotFoundError


class ActivityRepository:
    def __init__(self, cosmos):
        self.cosmos = cosmos

    @property
    def container(self):
        return self.cosmos.get_container("activity")

    async def coverage(self) -> dict:
        try:
            checkpoint = await self.container.read_item(
                item="checkpoint", partition_key="__collector__"
            )
        except CosmosResourceNotFoundError:
            return {"status": "unknown"}
        fresh = checkpoint.get("fresh_through")
        age = (
            (datetime.now(UTC) - datetime.fromisoformat(fresh)).total_seconds()
            if fresh
            else float("inf")
        )
        return {
            "collection_started_at": checkpoint.get("collection_started_at"),
            "fresh_through": fresh,
            "status": "observed" if age < 1200 else "stale",
        }

    async def rows(
        self,
        *,
        kind,
        start,
        end,
        feature=None,
        business_units=None,
        template_id=None,
        user_id=None,
        before=None,
        limit=None,
    ):
        clauses = ["c.kind = @kind", "c.day >= @start", "c.day <= @end"]
        parameters = [
            {"name": "@kind", "value": kind},
            {"name": "@start", "value": start},
            {"name": "@end", "value": end},
        ]
        for name, value in (
            ("feature", feature),
            ("template_id", template_id),
            ("user_id", user_id),
        ):
            if value:
                clauses.append(f"c.{name} = @{name}")
                parameters.append({"name": f"@{name}", "value": value})
        if business_units is not None:
            clauses.append(
                "EXISTS(SELECT VALUE bu FROM bu IN c.business_unit_ids WHERE ARRAY_CONTAINS(@business_units, bu))"
            )
            parameters.append({"name": "@business_units", "value": business_units})
        if before:
            clauses.append("c.sort_key < @before")
            parameters.append({"name": "@before", "value": before})
        selection = f"TOP {int(limit)} " if limit else ""
        ordering = " ORDER BY c.sort_key DESC" if kind == "event" else ""
        fields = (
            "*"
            if kind == "event"
            else "c.user_id, c.day, c.feature, c.template_id, c.source, c.initiator, c.availability, c.business_unit_ids, c.exposed, c.successes, c.stages, c.milestones"
        )
        query = (
            f"SELECT {selection}{fields} FROM c WHERE {' AND '.join(clauses)}{ordering}"
        )
        return [
            row
            async for row in self.container.query_items(
                query=query,
                parameters=parameters,
                max_item_count=min(int(limit), 1000) if limit else 1000,
            )
        ]

    async def actor_names(self, user_ids: list[str]) -> dict[str, str]:
        if not user_ids:
            return {}
        # Canonical names belong only to the administrator report response,
        # never to telemetry or the activity container. One bounded lookup.
        users = self.cosmos.get_container("auth").query_items(
            query="SELECT c.id, c.name, c.full_name FROM c WHERE c.type = 'user' AND ARRAY_CONTAINS(@ids, c.id)",
            parameters=[{"name": "@ids", "value": sorted(set(user_ids))}],
        )
        return {
            user["id"]: user.get("name") or user.get("full_name") or "User"
            async for user in users
        }

    async def active_user_ids(self, since: str, business_units=None) -> set[str]:
        parameters = [{"name": "@since", "value": since}]
        query = "SELECT DISTINCT VALUE c.user_id FROM c WHERE c.kind = 'event' AND c.timestamp >= @since AND c.stage != 'exposed'"
        if business_units is not None:
            query += " AND EXISTS(SELECT VALUE bu FROM bu IN c.business_unit_ids WHERE ARRAY_CONTAINS(@units, bu))"
            parameters.append({"name": "@units", "value": business_units})
        return {
            user
            async for user in self.container.query_items(
                query=query, parameters=parameters
            )
        }
