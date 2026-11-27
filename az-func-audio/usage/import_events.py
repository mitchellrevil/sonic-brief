"""Replay-safe Log Analytics import. Timer lease serializes each environment."""

from datetime import UTC, datetime, timedelta
import json
import os

from azure.cosmos.exceptions import (
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)
from azure.identity import DefaultAzureCredential
from azure.monitor.query import LogsQueryClient, LogsQueryStatus

from config import AppConfig
from core.telemetry import (
    EVENT_NAME,
    FEATURES,
    STAGES,
    approved_attributes,
    opaque_id,
    opaque_template_id,
    opaque_user_id,
)
from usage.daily_summaries import (
    daily_summaries,
    london_day,
    merge_daily_summary,
)
from jobs.job_records import JobRecords


MAX_QUERY_COUNT = 15
MAX_QUERY_ROWS = 5000


class UsageImporter:
    def __init__(self, cosmos, query_client, workspace_id):
        self.cosmos = cosmos
        self.container = cosmos.database.get_container_client(
            f"{cosmos.config.cosmos_prefix}activity"
        )
        self.query_client = query_client
        self.workspace_id = workspace_id

    def collect(self, now=None):
        now = now or datetime.now(UTC)
        self._collection_time = now
        self._query_count = 0
        self._template_references = None
        checkpoint = self._load_checkpoint(now)
        if checkpoint is None:
            return
        start = max(
            datetime.fromisoformat(checkpoint["collection_started_at"]),
            datetime.fromisoformat(checkpoint["fresh_through"]) - timedelta(minutes=15),
            now - timedelta(days=30),
        )
        # Bound catch-up work. Remaining windows resume on the next invocation.
        end = min(now, start + timedelta(hours=1))
        events = self._query_window(start, end)
        affected_days = self._persist_events(events)
        self._rebuild_daily_summaries(affected_days, now)
        checkpoint["fresh_through"] = end.isoformat()
        checkpoint["last_import_count"] = len(events)
        checkpoint["last_success_at"] = now.isoformat()
        self.container.upsert_item(checkpoint)

    def _load_checkpoint(self, now):
        try:
            checkpoint = self.container.read_item(
                item="checkpoint", partition_key="__collector__"
            )
        except CosmosResourceNotFoundError:
            # History begins at rollout, rather than backfilling historical logs.
            checkpoint = {
                "id": "checkpoint",
                "user_id": "__collector__",
                "kind": "checkpoint",
                "collection_started_at": now.isoformat(),
                "fresh_through": now.isoformat(),
                "ttl": -1,
            }
            self.container.create_item(checkpoint)
            return None
        return checkpoint

    def _persist_events(self, events):
        affected_days = set()
        for event in events:
            affected_days.add((event["user_id"], event["day"]))
            try:
                self.container.create_item(event)
            except CosmosResourceExistsError:
                pass
        return affected_days

    def _rebuild_daily_summaries(self, affected_days, now):
        # Recalculate even when every event was previously written. This repairs
        # a crash after raw persistence but before summaries/checkpoint commit.
        for user_id, day in sorted(affected_days):
            raw = list(
                self.container.query_items(
                    query="SELECT * FROM c WHERE c.kind = 'event' AND c.day = @day",
                    parameters=[{"name": "@day", "value": day}],
                    partition_key=user_id,
                )
            )
            for summary in daily_summaries(raw, now):
                try:
                    previous = self.container.read_item(
                        item=summary["id"], partition_key=user_id
                    )
                except CosmosResourceNotFoundError:
                    previous = None
                self.container.upsert_item(merge_daily_summary(summary, previous))

    def _query_window(self, start, end):
        self._query_count += 1
        if self._query_count > MAX_QUERY_COUNT:
            raise RuntimeError(
                "Activity import exceeded query budget; checkpoint retained"
            )
        query = f"AppEvents | where TimeGenerated between (datetime({start.isoformat()}) .. datetime({end.isoformat()})) | where Name == '{EVENT_NAME}' | project Properties | take {MAX_QUERY_ROWS}"
        result = self.query_client.query_workspace(
            self.workspace_id, query, timespan=(start, end), server_timeout=60
        )
        if result.status != LogsQueryStatus.SUCCESS:
            raise RuntimeError(
                "Activity monitoring query was incomplete; checkpoint retained"
            )
        rows = [row for table in result.tables for row in table.rows]
        if len(rows) >= MAX_QUERY_ROWS:
            if (end - start).total_seconds() < 1:
                raise RuntimeError(
                    "Activity query density exceeds collector capacity; checkpoint retained"
                )
            middle = start + (end - start) / 2
            return self._query_window(start, middle) + self._query_window(middle, end)
        events = []
        for row in rows:
            try:
                properties = json.loads(row[0]) if isinstance(row[0], str) else row[0]
            except (ValueError, TypeError):
                continue
            if not isinstance(properties, dict):
                continue
            event = self._parse_event(properties, self._collection_time)
            if event:
                events.append(event)
        return events

    def _parse_event(self, properties, now):
        if (
            str(properties.get("schema_version")) != "1"
            or properties.get("feature") not in FEATURES
            or properties.get("stage") not in STAGES
        ):
            return None
        identifiers = {
            "user_id": opaque_user_id(properties.get("user_id")),
            "event_id": opaque_id(properties.get("event_id")),
            "action_id": opaque_id(properties.get("action_id")),
        }
        if not all(identifiers.values()):
            return None
        try:
            timestamp = datetime.fromisoformat(
                str(properties["timestamp"]).replace("Z", "+00:00")
            )
            if (
                timestamp.tzinfo is None
                or timestamp < now - timedelta(days=30)
                or timestamp > now + timedelta(minutes=5)
            ):
                return None
        except (ValueError, KeyError):
            return None
        event = approved_attributes(properties)
        event.pop("microsoft.custom_event.name", None)
        event["schema_version"] = 1
        event.update(identifiers)
        event["timestamp"] = timestamp.astimezone(UTC).isoformat()
        event.update(
            {
                "id": event["event_id"],
                "kind": "event",
                "day": london_day(event["timestamp"]),
                "sort_key": event["timestamp"] + "|" + event["event_id"],
                "ttl": max(
                    1, int((timestamp + timedelta(days=30) - now).total_seconds())
                ),
            }
        )
        self._resolve_dimensions(event)
        return event

    def _resolve_dimensions(self, event):
        # Browser claims cannot select reporting scope. Resolve from persisted
        # job/template and account documents; unknown references stay unscoped.
        template_id = event.get("template_id")
        if event.get("job_id"):
            try:
                job = self.cosmos.get_job_by_id(event["job_id"])
            except Exception as exc:
                if not isinstance(exc, CosmosResourceNotFoundError) and not isinstance(
                    exc.__cause__, CosmosResourceNotFoundError
                ):
                    raise
                job = None
            if job:
                template_id = job.get("prompt_subcategory_id")
                if job.get("source") == "teams" or job.get("teams_event_id"):
                    event["source"] = "teams"
                elif (job.get("recording_settings") or {}).get("capture_mode"):
                    event["source"] = "recording"
                else:
                    event["source"] = "upload"
        if template_id and template_id.startswith("template_sha256_"):
            if getattr(self, "_template_references", None) is None:
                templates = list(
                    self.cosmos.prompts_container.query_items(
                        query="SELECT TOP 10001 c.id FROM c WHERE c.type = 'prompt_subcategory'",
                        enable_cross_partition_query=True,
                    )
                )
                if len(templates) > 10000:
                    raise RuntimeError(
                        "Activity template reference lookup exceeded capacity"
                    )
                self._template_references = {
                    opaque_template_id(template["id"]): template["id"]
                    for template in templates
                }
            template_id = self._template_references.get(template_id)
        event["template_id"] = template_id
        units = set()
        if template_id:
            templates = list(
                self.cosmos.prompts_container.query_items(
                    query="SELECT * FROM c WHERE c.id = @id",
                    parameters=[{"name": "@id", "value": template_id}],
                    enable_cross_partition_query=True,
                )
            )
            if templates:
                category_id = (
                    templates[0].get("folder_id")
                    or templates[0].get("parent_category_id")
                    or templates[0].get("category_id")
                )
                visited = set()
                while category_id and category_id not in visited:
                    visited.add(category_id)
                    categories = list(
                        self.cosmos.prompts_container.query_items(
                            query="SELECT * FROM c WHERE c.id = @id AND c.type = 'prompt_category'",
                            parameters=[{"name": "@id", "value": category_id}],
                            enable_cross_partition_query=True,
                        )
                    )
                    if not categories:
                        break
                    category = categories[0]
                    if category.get("business_unit_id"):
                        units.add(category["business_unit_id"])
                        break
                    parent = category.get("parent_id") or category.get(
                        "parent_category_id"
                    )
                    if not parent:
                        units.add(category["id"])
                    category_id = parent
        else:
            auth = self.cosmos.database.get_container_client(
                f"{self.cosmos.config.cosmos_prefix}auth"
            )
            users = list(
                auth.query_items(
                    query="SELECT c.business_unit_ids FROM c WHERE c.id = @id AND c.type = 'user'",
                    parameters=[{"name": "@id", "value": event["user_id"]}],
                    enable_cross_partition_query=True,
                )
            )
            if users:
                units.update(users[0].get("business_unit_ids") or [])
        event["business_unit_ids"] = sorted(units)


def import_activity():
    config = AppConfig()
    with DefaultAzureCredential() as credential:
        with LogsQueryClient(credential) as queries:
            cosmos = JobRecords(config)
            # The synchronous Cosmos SDK exposes a context manager, not close().
            with cosmos.client:
                UsageImporter(
                    cosmos, queries, os.environ["SONIC_LOG_WORKSPACE_ID"]
                ).collect()
