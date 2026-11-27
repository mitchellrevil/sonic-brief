"""Distinct users are unions across dates, never sums of daily counts."""

from collections import defaultdict
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")
SUCCESS_MILESTONES = {
    "recording_normal": "completed",
    "recording_hybrid": "completed",
    "system_audio": "captured",
    "voice_isolation": "applied",
    "submission": "accepted",
    "processing": "completed",
    "reprocessing": "completed",
    "analysis_chat": "completed",
    "chat_patch": "applied",
}


def london_day(timestamp: str) -> str:
    return (
        datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        .astimezone(LONDON)
        .date()
        .isoformat()
    )


def is_success(event: dict) -> bool:
    if event["stage"] != "succeeded":
        return False
    required = SUCCESS_MILESTONES.get(event["feature"])
    return required is None or event.get("milestone") == required


def daily_summaries(events: list[dict], now: datetime) -> list[dict]:
    groups = {}
    # Replays are idempotent even if the workspace query returns duplicates.
    unique = {event["event_id"]: event for event in events}
    for event in unique.values():
        day = london_day(event["timestamp"])
        key = (
            event["user_id"],
            day,
            event["feature"],
            event.get("template_id") or "",
            event.get("source") or "",
            event.get("initiator") or "",
            event.get("availability") or "available",
        )
        if key not in groups:
            import uuid

            identity = str(uuid.uuid5(uuid.NAMESPACE_URL, ":".join(key)))
            expires_at = (
                datetime.fromisoformat(day)
                .replace(tzinfo=LONDON)
                .astimezone(UTC)
                .timestamp()
                + 365 * 86400
            )
            groups[key] = {
                "id": f"daily:{identity}",
                "kind": "daily",
                "user_id": key[0],
                "day": day,
                "feature": key[2],
                "template_id": event.get("template_id"),
                "source": event.get("source"),
                "initiator": event.get("initiator"),
                "availability": key[6],
                "business_unit_ids": [],
                "exposed": False,
                "successes": 0,
                "stages": {},
                "ttl": max(1, int(expires_at - now.timestamp())),
            }
        summary = groups[key]
        summary["business_unit_ids"] = sorted(
            set(summary["business_unit_ids"]) | set(event.get("business_unit_ids", []))
        )
        stage = event["stage"]
        summary["stages"][stage] = summary["stages"].get(stage, 0) + 1
        summary["exposed"] |= (
            stage == "exposed" and summary["availability"] != "unavailable"
        )
        summary["successes"] += int(is_success(event))
        summary.setdefault("event_ids_by_stage", {}).setdefault(stage, []).append(
            event["event_id"]
        )
        if event.get("milestone"):
            milestone = f"{stage}:{event['milestone']}"
            summary.setdefault("event_ids_by_milestone", {}).setdefault(
                milestone, []
            ).append(event["event_id"])
            summary.setdefault("milestones", {})[milestone] = len(
                summary["event_ids_by_milestone"][milestone]
            )
        if is_success(event):
            summary.setdefault("successful_event_ids", []).append(event["event_id"])
    return list(groups.values())


def merge_daily_summary(current: dict, previous: dict | None) -> dict:
    """Keep daily counts when the oldest raw records expire during a replay."""
    if not previous:
        return current
    stages = {}
    for stage in set(current["event_ids_by_stage"]) | set(
        previous.get("event_ids_by_stage", {})
    ):
        stages[stage] = sorted(
            set(current["event_ids_by_stage"].get(stage, []))
            | set(previous.get("event_ids_by_stage", {}).get(stage, []))
        )
    successful = sorted(
        set(current.get("successful_event_ids", []))
        | set(previous.get("successful_event_ids", []))
    )
    milestones = {}
    for key in set(current.get("event_ids_by_milestone", {})) | set(
        previous.get("event_ids_by_milestone", {})
    ):
        milestones[key] = sorted(
            set(current.get("event_ids_by_milestone", {}).get(key, []))
            | set(previous.get("event_ids_by_milestone", {}).get(key, []))
        )
    return {
        **current,
        "event_ids_by_stage": stages,
        "successful_event_ids": successful,
        "event_ids_by_milestone": milestones,
        "milestones": {key: len(ids) for key, ids in milestones.items()},
        "stages": {stage: len(ids) for stage, ids in stages.items()},
        "successes": len(successful),
        "exposed": bool(stages.get("exposed"))
        and current.get("availability") != "unavailable",
        "business_unit_ids": sorted(
            set(current["business_unit_ids"])
            | set(previous.get("business_unit_ids", []))
        ),
    }


def adoption_report(
    rows: list[dict], features: list[str], unavailable: set[str]
) -> dict:
    feature_rows = defaultdict(list)
    daily_user_ids = defaultdict(set)
    daily_uses = defaultdict(int)
    successful_user_ids = set()
    total_uses = 0
    for row in rows:
        feature_rows[row["feature"]].append(row)
        if row["successes"] and row.get("initiator") != "administrator_recovery":
            successful_user_ids.add(row["user_id"])
            total_uses += row["successes"]
            daily_user_ids[row["day"]].add(row["user_id"])
            daily_uses[row["day"]] += row["successes"]
    reports = [
        _feature_adoption(feature, feature_rows[feature], unavailable)
        for feature in features
    ]
    return {
        "successful_users": len(successful_user_ids) if rows else None,
        "total_uses": total_uses if rows else None,
        "features": reports,
        "trends": [
            {
                "day": day,
                "successful_users": len(daily_user_ids[day]),
                "total_uses": daily_uses[day],
            }
            for day in sorted(daily_user_ids)
        ],
    }


def _feature_adoption(
    feature: str, feature_rows: list[dict], unavailable: set[str]
) -> dict:
    """Summarize one feature while keeping administrator recovery separately visible."""
    is_unsupported = bool(feature_rows) and all(
        row.get("availability") == "unavailable" and not row["successes"]
        for row in feature_rows
    )
    if feature in unavailable or is_unsupported or not feature_rows:
        availability = "unknown"
        if feature in unavailable or is_unsupported:
            availability = "unavailable"
        return {"feature": feature, "availability": availability}
    user_rows = [
        row for row in feature_rows if row.get("initiator") != "administrator_recovery"
    ]
    exposed_user_ids = {row["user_id"] for row in user_rows if row["exposed"]}
    successful_days_by_user = defaultdict(set)
    stage_counts = defaultdict(int)
    milestone_counts = defaultdict(int)
    uses_by_source = defaultdict(int)
    uses_by_initiator = defaultdict(int)
    for row in feature_rows:
        if row["successes"] and row.get("initiator") != "administrator_recovery":
            successful_days_by_user[row["user_id"]].add(row["day"])
        if row.get("initiator"):
            uses_by_initiator[row["initiator"]] += row["successes"]
        if row.get("initiator") == "administrator_recovery":
            continue
        if row.get("source"):
            uses_by_source[row["source"]] += row["successes"]
        for stage, count in row["stages"].items():
            stage_counts[stage] += count
        for milestone, count in row.get("milestones", {}).items():
            milestone_counts[milestone] += count
    # Numerator intersects feature_rows eligibility; authoritative server events
    # may survive when a browser exposure was dropped.
    exposed_successful_user_ids = exposed_user_ids & successful_days_by_user.keys()
    return {
        "feature": feature,
        "availability": "observed",
        "exposed_users": len(exposed_user_ids),
        "successful_users": len(successful_days_by_user),
        "total_uses": sum(row["successes"] for row in user_rows),
        "repeat_users": sum(
            len(days) >= 2 for days in successful_days_by_user.values()
        ),
        "observed_adoption": len(exposed_successful_user_ids) / len(exposed_user_ids)
        if exposed_user_ids
        else None,
        "stages": dict(stage_counts),
        "milestones": dict(milestone_counts),
        "uses_by_source": dict(uses_by_source),
        "uses_by_initiator": dict(uses_by_initiator),
    }
