from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
import uuid
from unittest.mock import MagicMock

from azure.cosmos.exceptions import (
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)
from azure.monitor.query import LogsQueryStatus
import pytest

from usage.import_events import UsageImporter
import usage.import_events as activity_collector


class ActivityContainer:
    def __init__(self):
        self.documents = {}
        self.fail_summary_once = False

    def read_item(self, item, partition_key):
        if (partition_key, item) not in self.documents:
            raise CosmosResourceNotFoundError(status_code=404)
        return self.documents[(partition_key, item)].copy()

    def create_item(self, document):
        key = (document["user_id"], document["id"])
        if key in self.documents:
            raise CosmosResourceExistsError(status_code=409)
        self.documents[key] = document.copy()

    def upsert_item(self, document):
        if self.fail_summary_once and document["kind"] == "daily":
            self.fail_summary_once = False
            raise OSError("summary write interrupted")
        self.documents[(document["user_id"], document["id"])] = document.copy()

    def query_items(self, query, parameters, partition_key):
        day = parameters[0]["value"]
        return [
            document.copy()
            for (user, _), document in self.documents.items()
            if user == partition_key
            and document["kind"] == "event"
            and document["day"] == day
        ]


def build_collector():
    container = ActivityContainer()
    cosmos = MagicMock()
    cosmos.config.cosmos_prefix = "voice_"
    cosmos.database.get_container_client.return_value = container
    queries = MagicMock()
    collector = UsageImporter(cosmos, queries, "workspace")
    collector._resolve_dimensions = lambda event: event.update(
        business_unit_ids=["unit-a"]
    )
    return collector, container, queries


@pytest.mark.parametrize("fails", [False, True])
def test_import_uses_synchronous_cosmos_client_lifecycle(monkeypatch, fails):
    from azure.cosmos import CosmosClient

    cosmos = MagicMock()
    cosmos.client = MagicMock(spec=CosmosClient)
    collector = MagicMock()
    if fails:
        collector.collect.side_effect = RuntimeError("monitor unavailable")
    monkeypatch.setattr(activity_collector, "AppConfig", MagicMock())
    monkeypatch.setattr(activity_collector, "DefaultAzureCredential", MagicMock())
    monkeypatch.setattr(activity_collector, "LogsQueryClient", MagicMock())
    monkeypatch.setattr(
        activity_collector, "JobRecords", MagicMock(return_value=cosmos)
    )
    monkeypatch.setattr(
        activity_collector, "UsageImporter", MagicMock(return_value=collector)
    )
    monkeypatch.setenv("SONIC_LOG_WORKSPACE_ID", "workspace")
    if fails:
        with pytest.raises(RuntimeError, match="monitor unavailable"):
            activity_collector.import_activity()
    else:
        activity_collector.import_activity()
    collector.collect.assert_called_once()
    cosmos.client.__enter__.assert_called_once()
    cosmos.client.__exit__.assert_called_once()


def properties(now):
    return {
        "schema_version": "1",
        "feature": "analysis_edit",
        "stage": "succeeded",
        "user_id": str(uuid.uuid4()),
        "action_id": str(uuid.uuid4()),
        "event_id": str(uuid.uuid4()),
        "timestamp": now.isoformat(),
        "milestone": "saved",
        "file_name": "private.docx",
        "chat_text": "private",
    }


def test_password_identity_and_template_scope_use_canonical_documents():
    cosmos = MagicMock()
    cosmos.config.cosmos_prefix = "voice_"
    template = "subcategory_1720000000000_11111111111141118111111111111111"
    cosmos.prompts_container.query_items.side_effect = [
        [{"id": template, "folder_id": "category_1720000000001"}],
        [{"id": "category_1720000000001", "parent_id": "category_1720000000002"}],
        [
            {
                "id": "category_1720000000002",
                "business_unit_id": "category_1720000000002",
            }
        ],
    ]
    collector = UsageImporter(cosmos, MagicMock(), "workspace")
    now = datetime(2026, 10, 7, 12, tzinfo=UTC)
    contract = properties(now)
    contract.update(
        user_id="user_1720000000000", template_id=template, business_unit_ids=["forged"]
    )
    parsed = collector._parse_event(contract, now)
    assert parsed["user_id"] == "user_1720000000000"
    assert parsed["template_id"] == template
    assert parsed["business_unit_ids"] == ["category_1720000000002"]


def test_crash_after_raw_write_is_repaired_on_overlap_replay():
    collector, container, queries = build_collector()
    started = datetime(2026, 10, 7, 12, tzinfo=UTC)
    collector.collect(started)
    event = properties(started + timedelta(minutes=1))
    queries.query_workspace.return_value = SimpleNamespace(
        status=LogsQueryStatus.SUCCESS,
        tables=[SimpleNamespace(rows=[[event], [event]])],
    )
    container.fail_summary_once = True
    with pytest.raises(OSError):
        collector.collect(started + timedelta(minutes=5))
    assert (
        container.read_item("checkpoint", "__collector__")["fresh_through"]
        == started.isoformat()
    )
    collector.collect(started + timedelta(minutes=5))
    raw = [
        document
        for document in container.documents.values()
        if document["kind"] == "event"
    ]
    summaries = [
        document
        for document in container.documents.values()
        if document["kind"] == "daily"
    ]
    assert len(raw) == 1
    assert summaries[0]["successes"] == 1
    assert "private" not in str(raw)
    assert 29 * 86400 < raw[0]["ttl"] <= 30 * 86400
    assert 364 * 86400 < summaries[0]["ttl"] <= 366 * 86400
    first_checkpoint = container.read_item("checkpoint", "__collector__")
    collector.collect(started + timedelta(minutes=10))
    assert summaries[0]["successes"] == 1
    assert (
        container.read_item("checkpoint", "__collector__")["collection_started_at"]
        == first_checkpoint["collection_started_at"]
    )


def test_partial_monitoring_query_retains_checkpoint():
    collector, container, queries = build_collector()
    started = datetime(2026, 10, 7, 12, tzinfo=UTC)
    collector.collect(started)
    queries.query_workspace.return_value = SimpleNamespace(
        status=LogsQueryStatus.PARTIAL
    )
    with pytest.raises(RuntimeError, match="incomplete"):
        collector.collect(started + timedelta(minutes=5))
    assert (
        container.read_item("checkpoint", "__collector__")["fresh_through"]
        == started.isoformat()
    )


def test_invalid_unknown_expired_or_nonopaque_events_are_rejected():
    collector, _, _ = build_collector()
    now = datetime(2026, 10, 7, 12, tzinfo=UTC)
    for overrides in [
        {"schema_version": 2},
        {"feature": "heartbeat"},
        {"user_id": "private@example.org"},
        {"timestamp": (now - timedelta(days=31)).isoformat()},
        {"timestamp": "2026-10-07T12:00:00"},
    ]:
        assert collector._parse_event({**properties(now), **overrides}, now) is None


def test_entra_user_id_is_retained_for_canonical_dimension_resolution():
    cosmos = MagicMock()
    cosmos.config.cosmos_prefix = "voice_"
    auth = cosmos.database.get_container_client.return_value
    auth.query_items.return_value = [{"business_unit_ids": ["unit-a"]}]
    collector = UsageImporter(cosmos, MagicMock(), "workspace")
    now = datetime(2026, 10, 7, 12, tzinfo=UTC)
    identity = "entra_11111111-1111-4111-8111-111111111111_22222222-2222-4222-8222-222222222222"
    imported = collector._parse_event({**properties(now), "user_id": identity}, now)
    assert imported["user_id"] == identity
    assert imported["business_unit_ids"] == ["unit-a"]
    assert auth.query_items.call_args.kwargs["parameters"] == [
        {"name": "@id", "value": identity}
    ]
    assert (
        collector._parse_event({**properties(now), "event_id": identity}, now) is None
    )


def test_reporting_scope_and_source_come_from_persisted_job_and_template():
    cosmos = MagicMock()
    cosmos.config.cosmos_prefix = "voice_"
    template, child, root, job_id = [str(uuid.uuid4()) for _ in range(4)]
    cosmos.get_job_by_id.return_value = {
        "prompt_subcategory_id": template,
        "source": "teams",
    }
    cosmos.prompts_container.query_items.side_effect = [
        [{"id": template, "category_id": child}],
        [{"id": child, "parent_category_id": root}],
        [{"id": root}],
    ]
    collector = UsageImporter(cosmos, MagicMock(), "workspace")
    event = {
        "job_id": job_id,
        "source": "upload",
        "template_id": str(uuid.uuid4()),
        "business_unit_ids": ["forged"],
    }
    collector._resolve_dimensions(event)
    assert event["source"] == "teams"
    assert event["template_id"] == template
    assert event["business_unit_ids"] == [root]


def test_dense_monitoring_results_never_advance_checkpoint_or_grow_without_bound():
    collector, container, queries = build_collector()
    started = datetime(2026, 10, 7, 12, tzinfo=UTC)
    collector.collect(started)
    queries.query_workspace.return_value = SimpleNamespace(
        status=LogsQueryStatus.SUCCESS, tables=[SimpleNamespace(rows=[[{}]] * 5000)]
    )
    with pytest.raises(RuntimeError, match="capacity|budget"):
        collector.collect(started + timedelta(minutes=5))
    assert queries.query_workspace.call_count <= 15
    assert (
        container.read_item("checkpoint", "__collector__")["fresh_through"]
        == started.isoformat()
    )


def test_legacy_template_reference_resolves_canonical_scope_without_exporting_name():
    from core.telemetry import opaque_template_id

    legacy = "subcategory_1720000000000_Private meeting name"
    reference = opaque_template_id(legacy)
    assert reference.startswith("template_sha256_")
    assert "Private" not in reference
    cosmos = MagicMock()
    cosmos.config.cosmos_prefix = "voice_"
    cosmos.prompts_container.query_items.side_effect = [
        [{"id": legacy}],
        [{"id": legacy, "category_id": "category_1720000000001"}],
        [
            {
                "id": "category_1720000000001",
                "business_unit_id": "category_1720000000001",
            }
        ],
    ]
    collector = UsageImporter(cosmos, MagicMock(), "workspace")
    event = {"template_id": reference, "user_id": "user_1720000000000"}
    collector._resolve_dimensions(event)
    assert event["template_id"] == legacy
    assert event["business_unit_ids"] == ["category_1720000000001"]
