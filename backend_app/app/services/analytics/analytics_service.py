import asyncio
from datetime import UTC, datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Set
from azure.cosmos.exceptions import CosmosHttpResponseError

from ...core.logging import get_logger
from ...core.errors.database import ConnectionError as DatabaseConnectionError
from ...repositories.analytics import (
    AnalyticsAuditRepository,
    AnalyticsEventRepository,
    AnalyticsPromptRepository,
    AnalyticsReadRepository,
    AnalyticsUserCountRepository,
)
from ...repositories.users import UserRepository


logger = get_logger(__name__)

ANALYTICS_PARSE_ERRORS = (TypeError, ValueError)
ANALYTICS_READ_ERRORS = (
    CosmosHttpResponseError,
    DatabaseConnectionError,
    RuntimeError,
    ValueError,
    TypeError,
)
ANALYTICS_WRITE_ERRORS = (DatabaseConnectionError, RuntimeError, ValueError, TypeError)
USER_LOOKUP_ERRORS = (
    CosmosHttpResponseError,
    DatabaseConnectionError,
    RuntimeError,
    ValueError,
    TypeError,
)


async def resolve_prompt_category_ids_for_business_units(
    prompt_repository: AnalyticsPromptRepository,
    business_unit_ids: Optional[List[str]],
    logger: Any,
) -> List[str]:
    """Resolve prompt category IDs that belong to the given business units."""
    if not business_unit_ids:
        return []

    unique_business_unit_ids = [
        bu_id for bu_id in dict.fromkeys(business_unit_ids) if bu_id
    ]
    if not unique_business_unit_ids:
        return []

    # Business units are stored as root prompt_category documents. Some analytics
    # records are tagged directly with that root category id, so include it in
    # addition to child categories that carry business_unit_id.
    category_ids = set(unique_business_unit_ids)

    if not prompt_repository.is_available():
        logger.debug(
            "analytics.business_unit_prompt_scope_unavailable",
            business_unit_ids=business_unit_ids,
        )
        return sorted(category_ids)

    try:
        category_ids.update(
            await prompt_repository.list_category_ids_for_business_units(
                unique_business_unit_ids
            )
        )
        return sorted(category_ids)
    except CosmosHttpResponseError as exc:
        logger.warning(
            "analytics.business_unit_prompt_scope_query_failed",
            business_unit_ids=unique_business_unit_ids,
            status_code=exc.status_code,
        )
        return sorted(category_ids)


class AnalyticsService:
    def __init__(
        self,
        *,
        user_repository: UserRepository,
        analytics_read_repository: AnalyticsReadRepository,
        analytics_event_repository: AnalyticsEventRepository,
        activity_repository,
        analytics_audit_repository: AnalyticsAuditRepository,
        analytics_prompt_repository: AnalyticsPromptRepository,
        analytics_user_count_repository: AnalyticsUserCountRepository,
    ):
        self.user_repository = user_repository
        self.analytics_reads = analytics_read_repository
        self.analytics_events = analytics_event_repository
        self.activity_reads = activity_repository
        self.audit_reads = analytics_audit_repository
        self.prompt_reads = analytics_prompt_repository
        self.user_counts = analytics_user_count_repository
        self.logger = get_logger(__name__)

        self._analytics_records_available = self.analytics_reads.is_available()

    def close(self):
        self.logger.info("analytics_service.closed")

    async def track_job_event(
        self,
        job_id: str,
        user_id: str,
        event_type: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        resolved_user_email: Optional[str] = None
        try:
            user_doc = await self.user_repository.get_by_id(user_id)
            if user_doc:
                resolved_user_email = user_doc.get("email") or user_doc.get(
                    "preferred_username"
                )
        except USER_LOOKUP_ERRORS:
            resolved_user_email = None

        try:
            if self._analytics_records_available and (
                event_type in ("job_created", "job_uploaded")
                or any(
                    k in (metadata or {})
                    for k in (
                        "audio_duration_seconds",
                        "audio_duration_minutes",
                        "file_name",
                        "prompt_category_id",
                        "prompt_subcategory_id",
                    )
                )
            ):
                ts_iso = datetime.now(UTC).isoformat()
                ts_ms = int(datetime.now(UTC).timestamp() * 1000)
                analytics_id = f"analytics_job_{ts_ms}"

                audio_seconds = None
                audio_minutes = None
                if metadata:
                    audio_seconds = metadata.get(
                        "audio_duration_seconds"
                    ) or metadata.get("audio_duration")
                    audio_minutes = metadata.get("audio_duration_minutes")

                # If only seconds provided, compute minutes
                if audio_minutes is None and audio_seconds is not None:
                    try:
                        audio_minutes = float(audio_seconds) / 60.0
                    except ANALYTICS_PARSE_ERRORS as exc:
                        self.logger.debug(
                            "analytics.job_event_duration_conversion_failed",
                            job_id=job_id,
                            user_id=user_id,
                            error=str(exc),
                            exc_info=True,
                        )
                        audio_minutes = None

                analytics_doc = {
                    "id": analytics_id,
                    "type": "transcription_analytics",
                    "user_id": user_id,
                    "job_id": job_id,
                    "event_type": event_type,
                    "timestamp": ts_iso,
                    "audio_duration_minutes": float(audio_minutes)
                    if audio_minutes is not None
                    else None,
                    "audio_duration_seconds": float(audio_seconds)
                    if audio_seconds is not None
                    else None,
                    "file_name": (metadata.get("file_name") if metadata else None),
                    "file_extension": (
                        metadata.get("file_extension") if metadata else None
                    ),
                    "prompt_category_id": (
                        metadata.get("prompt_category_id") if metadata else None
                    ),
                    "prompt_subcategory_id": (
                        metadata.get("prompt_subcategory_id") if metadata else None
                    ),
                    "partition_key": user_id,
                }

                if resolved_user_email:
                    analytics_doc["email"] = resolved_user_email

                # Remove keys with None to keep documents compact
                analytics_doc = {
                    k: v for k, v in analytics_doc.items() if v is not None
                }

                try:
                    await self.analytics_events.create_record(analytics_doc)
                except CosmosHttpResponseError as e:
                    self.logger.warning(
                        "analytics.job_event_record_store_failed",
                        analytics_id=analytics_id,
                        job_id=job_id,
                        user_id=user_id,
                        status_code=e.status_code,
                    )
                except ANALYTICS_WRITE_ERRORS as e:
                    self.logger.error(
                        "analytics.job_event_record_store_unexpected_error",
                        analytics_id=analytics_id,
                        job_id=job_id,
                        error=str(e),
                        exc_info=True,
                    )

        except CosmosHttpResponseError as e:
            # Non-fatal; we already created the lightweight event
            self.logger.warning(
                "analytics.job_event_record_create_cosmos_failed",
                job_id=job_id,
                user_id=user_id,
                status_code=e.status_code,
            )
        except ANALYTICS_WRITE_ERRORS as e:
            # Non-fatal; we already created the lightweight event
            self.logger.error(
                "analytics.job_event_record_create_unexpected_error",
                job_id=job_id,
                user_id=user_id,
                error=str(e),
                exc_info=True,
            )

        return ""

    def _parse_iso(self, value: Optional[str]) -> Optional[datetime]:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed
        except ANALYTICS_PARSE_ERRORS:
            return None

    async def _get_latest_analytics_timestamp(self) -> Optional[str]:
        if not self._analytics_records_available:
            return None

        try:
            return await self.analytics_reads.get_latest_transcription_timestamp()
        except ANALYTICS_READ_ERRORS:
            self.logger.debug("analytics.latest_timestamp_query_failed", exc_info=True)
            return None

    async def get_user_analytics(self, user_id: str, days: int = 30) -> Dict[str, Any]:
        """
        Get user analytics from persisted analytics records.

        IMPORTANT: This queries persisted analytics records, which do NOT have TTL.
        Do not fall back to job documents, which expire and would corrupt analytics history.
        """
        end_dt = datetime.now(UTC)
        start_dt = end_dt - timedelta(days=days)
        minutes_total = 0.0
        jobs_count = 0

        if not self._analytics_records_available:
            self.logger.warning(
                "analytics.user_records_unavailable",
                user_id=user_id,
                days=days,
            )
            return {
                "user_id": user_id,
                "period_days": days,
                "start_date": start_dt.isoformat(),
                "end_date": end_dt.isoformat(),
                "analytics": {
                    "transcription_stats": {
                        "total_minutes": 0.0,
                        "total_jobs": 0,
                        "average_job_duration": 0.0,
                    }
                },
            }

        try:
            items = await self.analytics_reads.list_user_transcription_records(
                user_id=user_id,
                start_time_iso=start_dt.isoformat(),
                end_time_iso=end_dt.isoformat(),
            )

            for it in items:
                m = it.get("audio_duration_minutes")
                if m is None and it.get("audio_duration_seconds") is not None:
                    try:
                        m = float(it.get("audio_duration_seconds")) / 60.0
                    except (TypeError, ValueError):
                        m = None
                if isinstance(m, (int, float)):
                    minutes_total += float(m)
                    jobs_count += 1
        except CosmosHttpResponseError as e:
            self.logger.error(
                "analytics.user_summary_query_failed",
                user_id=user_id,
                days=days,
                status_code=e.status_code,
            )
        except ANALYTICS_READ_ERRORS as e:
            self.logger.error(
                "analytics.user_summary_query_unexpected_error",
                user_id=user_id,
                days=days,
                error=str(e),
                exc_info=True,
            )

        avg = (minutes_total / jobs_count) if jobs_count > 0 else 0.0
        return {
            "user_id": user_id,
            "period_days": days,
            "start_date": start_dt.isoformat(),
            "end_date": end_dt.isoformat(),
            "analytics": {
                "transcription_stats": {
                    "total_minutes": float(minutes_total),
                    "total_jobs": int(jobs_count),
                    "average_job_duration": float(avg),
                }
            },
        }

    async def get_user_analytics_details(
        self,
        *,
        user_id: str,
        days: int,
        limit: int,
        offset: int,
    ) -> Dict[str, Any]:
        """Return paginated analytics records and aggregates for a single user."""
        end_time = datetime.now(UTC)
        start_time = end_time - timedelta(days=days)

        if not self._analytics_records_available:
            return {
                "user_id": user_id,
                "period_days": days,
                "start_date": start_time.isoformat(),
                "end_date": end_time.isoformat(),
                "analytics": {
                    "total_jobs": 0,
                    "total_minutes": 0.0,
                    "period_days": days,
                },
                "items": [],
                "total": 0,
                "limit": limit,
                "offset": offset,
            }

        start_time_iso = start_time.isoformat()
        end_time_iso = end_time.isoformat()
        count_task = self.analytics_reads.count_user_analytics_records(
            user_id=user_id,
            start_time_iso=start_time_iso,
            end_time_iso=end_time_iso,
        )
        data_task = self.analytics_reads.list_user_analytics_records(
            user_id=user_id,
            start_time_iso=start_time_iso,
            end_time_iso=end_time_iso,
        )

        total_records, items = await asyncio.gather(count_task, data_task)

        items.sort(
            key=lambda item: self._parse_iso(
                item.get("timestamp") or item.get("created_at")
            )
            or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        items = items[int(offset) : int(offset) + int(limit)]

        total_minutes = 0.0
        total_jobs = 0
        for item in items:
            minutes = item.get("audio_duration_minutes")
            if isinstance(minutes, (int, float)):
                total_minutes += float(minutes)
            total_jobs += 1

        analytics_summary = {
            "total_jobs": total_jobs,
            "total_minutes": round(total_minutes, 2),
            "period_days": days,
        }

        return {
            "user_id": user_id,
            "period_days": days,
            "start_date": start_time.isoformat(),
            "end_date": end_time.isoformat(),
            "analytics": analytics_summary,
            "items": items,
            "total": total_records,
            "limit": limit,
            "offset": offset,
        }

    async def get_user_minutes_response(
        self, user_id: str, days: int = 30
    ) -> Dict[str, Any]:
        """Return minutes processed for a user in the UserMinutesResponse structure."""
        return await self.get_user_minutes_records(user_id=user_id, days=days)

    async def get_user_minutes_records(
        self, user_id: str, days: int = 30
    ) -> Dict[str, Any]:
        end_dt = datetime.now(UTC)
        start_dt = end_dt - timedelta(days=days)
        records: List[Dict[str, Any]] = []
        # Query only analytics persistence for transcription analytics records. Do not
        # fall back to job documents; analytics must come from persisted analytics records.
        if self._analytics_records_available:
            try:
                analytics_records = (
                    await self.analytics_reads.list_user_duration_records(
                        user_id=user_id,
                        start_time_iso=start_dt.isoformat(),
                        end_time_iso=end_dt.isoformat(),
                    )
                )
                for it in analytics_records:
                    minutes = it.get("audio_duration_minutes")
                    if minutes is None and it.get("audio_duration_seconds") is not None:
                        try:
                            minutes = float(it.get("audio_duration_seconds")) / 60.0
                        except ANALYTICS_PARSE_ERRORS as exc:
                            self.logger.debug(
                                "analytics.user_minutes_duration_conversion_failed",
                                user_id=user_id,
                                job_id=it.get("job_id"),
                                error=str(exc),
                                exc_info=True,
                            )
                            minutes = None
                    if minutes is None:
                        continue
                    records.append(
                        {
                            "job_id": it.get("job_id"),
                            "timestamp": it.get("timestamp"),
                            "event_type": it.get("event_type"),
                            "audio_duration_minutes": float(minutes),
                            "file_name": it.get("file_name"),
                            "prompt_category_id": it.get("prompt_category_id"),
                            "prompt_subcategory_id": it.get("prompt_subcategory_id"),
                        }
                    )
            except CosmosHttpResponseError as e:
                # If analytics record query fails, return empty records (no jobs fallback)
                self.logger.warning(
                    "analytics.user_minutes_query_failed",
                    user_id=user_id,
                    days=days,
                    status_code=e.status_code,
                )
            except ANALYTICS_READ_ERRORS as e:
                self.logger.error(
                    "analytics.user_minutes_query_unexpected_error",
                    user_id=user_id,
                    days=days,
                    error=str(e),
                    exc_info=True,
                )

        total_minutes = sum(r.get("audio_duration_minutes", 0.0) for r in records)
        records.sort(key=lambda r: r.get("timestamp") or "", reverse=True)
        return {
            "user_id": user_id,
            "period_days": days,
            "start_date": start_dt.isoformat(),
            "end_date": end_dt.isoformat(),
            "total_minutes": total_minutes,
            "total_records": len(records),
            "records": records,
        }

    async def _resolve_user_emails(self, user_ids: List[str]) -> Dict[str, str]:
        try:
            contacts = await self.user_repository.get_contact_details(user_ids)
            return {user_id: (contacts.get(user_id, {}).get("email")
                             or contacts.get(user_id, {}).get("preferred_username") or user_id)
                    for user_id in user_ids}
        except USER_LOOKUP_ERRORS as exc:
            self.logger.warning("analytics.contact_batch_read_failed", error_type=type(exc).__name__)

        # Retain independent point-read fallbacks when a contact batch fails.
        semaphore = asyncio.Semaphore(10)
        async def lookup(user_id):
            async with semaphore:
                try:
                    user = await self.user_repository.get_by_id(user_id)
                    email = (user.get("email") or user.get("preferred_username")) if user else None
                    return user_id, email or user_id
                except USER_LOOKUP_ERRORS as exc:
                    self.logger.debug("analytics.system_user_email_resolve_failed",
                                      user_id=user_id, error_type=type(exc).__name__)
                    return user_id, user_id
        return dict(await asyncio.gather(*(lookup(user_id) for user_id in user_ids)))

    async def get_system_analytics(
        self, days: int = 30, business_unit_ids: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """Return comprehensive system-level analytics including:
        - Raw analytics records
        - User activity aggregation (with user_ids)
        - Prompt usage leaderboard (with category names fetched)
        - Recent jobs (formatted with user emails and prompt names)
        - Active users count (from sessions in last 24h)
        - Peak active users
        """
        end_dt = datetime.now(UTC)
        start_dt = end_dt - timedelta(days=days)
        records: List[Dict[str, Any]] = []
        total_minutes = 0.0
        total_jobs = 0
        latest_available_timestamp: Optional[str] = None
        allowed_prompt_category_ids: Set[str] = set()

        if business_unit_ids:
            allowed_prompt_category_ids = set(
                await resolve_prompt_category_ids_for_business_units(
                    self.prompt_reads,
                    business_unit_ids,
                    self.logger,
                )
            )
            if not allowed_prompt_category_ids:
                allowed_prompt_category_ids = {
                    bu_id for bu_id in business_unit_ids if bu_id
                }

        try:
            if self._analytics_records_available:
                analytics_records = (
                    await self.analytics_reads.list_system_analytics_records(
                        start_time_iso=start_dt.isoformat(),
                        end_time_iso=end_dt.isoformat(),
                        prompt_category_ids=sorted(allowed_prompt_category_ids)
                        if business_unit_ids
                        else None,
                    )
                )

                for it in analytics_records:
                    minutes = it.get("audio_duration_minutes")
                    if minutes is None and it.get("audio_duration_seconds") is not None:
                        try:
                            minutes = float(it.get("audio_duration_seconds")) / 60.0
                        except ANALYTICS_PARSE_ERRORS as exc:
                            self.logger.debug(
                                "analytics.system_duration_conversion_failed",
                                record_id=it.get("id"),
                                error=str(exc),
                                exc_info=True,
                            )
                            minutes = None
                    # Include record even without duration for comprehensive data
                    record = {
                        "id": it.get("id"),
                        "job_id": it.get("job_id") or it.get("id"),
                        "user_id": it.get("user_id"),
                        "timestamp": it.get("timestamp") or it.get("created_at"),
                        "audio_duration_minutes": float(minutes)
                        if minutes is not None
                        else 0.0,
                        "file_name": it.get("file_name"),
                        "prompt_category_id": it.get("prompt_category_id"),
                        "prompt_subcategory_id": it.get("prompt_subcategory_id"),
                        "prompt_id": it.get("prompt_id"),  # Fallback field
                    }
                    records.append(record)
                    if minutes is not None:
                        total_minutes += float(minutes)
                        total_jobs += 1
        except CosmosHttpResponseError as e:
            # Non-fatal: we'll try fallback below
            self.logger.warning(
                "analytics.system_records_query_failed",
                days=days,
                status_code=e.status_code,
            )
        except ANALYTICS_READ_ERRORS as e:
            self.logger.error(
                "analytics.system_records_query_unexpected_error",
                days=days,
                error=str(e),
                exc_info=True,
            )

        # DO NOT FALL BACK TO JOB DOCUMENTS.
        # They expire, so using them would corrupt analytics history.
        # If analytics records are not in analytics persistence, they should not be retrieved
        # as using expired job data would invalidate the analytics feature.
        # All transcription events should be stored as analytics records by track_job_event().
        if not records:
            latest_available_timestamp = await self._get_latest_analytics_timestamp()
            if latest_available_timestamp:
                self.logger.info(
                    "analytics.system_records_period_empty",
                    days=days,
                    business_unit_ids=business_unit_ids,
                    start_date=start_dt.isoformat(),
                    end_date=end_dt.isoformat(),
                    latest_available_timestamp=latest_available_timestamp,
                )
            else:
                self.logger.warning(
                    "analytics.system_records_empty",
                    days=days,
                    business_unit_ids=business_unit_ids,
                    start_date=start_dt.isoformat(),
                    end_date=end_dt.isoformat(),
                )

        # Aggregate user activity
        user_activity = {}
        for item in records:
            user_id = item.get("user_id")
            if user_id:
                if user_id not in user_activity:
                    user_activity[user_id] = {
                        "user_id": user_id,
                        "total_jobs": 0,
                        "total_minutes": 0.0,
                    }
                user_activity[user_id]["total_jobs"] += 1
                minutes = item.get("audio_duration_minutes", 0)
                if isinstance(minutes, (int, float)):
                    user_activity[user_id]["total_minutes"] += minutes

        users_list = sorted(
            user_activity.values(), key=lambda x: x["total_jobs"], reverse=True
        )

        # Aggregate prompt usage
        prompt_usage = {}
        for item in records:
            prompt_id = item.get("prompt_category_id") or item.get("prompt_id")
            if prompt_id:
                if prompt_id not in prompt_usage:
                    prompt_usage[prompt_id] = {
                        "prompt_id": prompt_id,
                        "total_jobs": 0,
                        "total_minutes": 0.0,
                    }
                prompt_usage[prompt_id]["total_jobs"] += 1
                minutes = item.get("audio_duration_minutes", 0)
                if isinstance(minutes, (int, float)):
                    prompt_usage[prompt_id]["total_minutes"] += minutes

        prompts_list = sorted(
            prompt_usage.values(), key=lambda x: x["total_jobs"], reverse=True
        )

        # Fetch category names for prompts
        category_name_map = {}
        try:
            if self.prompt_reads.is_available():
                category_ids = [
                    p["prompt_id"] for p in prompts_list if p.get("prompt_id")
                ]
                category_name_map = await self.prompt_reads.get_category_names(
                    category_ids
                )
        except ANALYTICS_READ_ERRORS as e:
            self.logger.warning(
                "analytics.category_names_fetch_failed",
                error=str(e),
                error_type=type(e).__name__,
            )

        # Add names to prompts and convert to final format
        for prompt in prompts_list:
            prompt["prompt_name"] = category_name_map.get(
                prompt["prompt_id"], prompt["prompt_id"]
            )
            del prompt["prompt_id"]

        # Resolve display contacts using the existing user cache and bounded misses.
        user_email_map: Dict[str, str] = {}
        # Only resolve emails for records that don't have one yet (or have a known-bad fallback)
        user_ids_all = sorted(
            {
                item.get("user_id")
                for item in records
                if item.get("user_id")
                and (not item.get("email") or item.get("email") == item.get("user_id"))
            }
        )
        if user_ids_all:
            user_email_map = await self._resolve_user_emails(user_ids_all)

        # Attach email to each record for client display
        for item in records:
            uid = item.get("user_id")
            if not uid:
                continue
            existing_email = item.get("email")
            if not existing_email or existing_email == uid:
                item["email"] = user_email_map.get(uid, uid)

        # Get recent jobs (last 10)
        recent_jobs_raw = sorted(
            records, key=lambda x: x.get("timestamp", ""), reverse=True
        )[:10]

        # Format recent jobs
        recent_jobs = [
            {
                "id": str(item.get("id", "")),
                "job_id": str(item.get("job_id", "") or item.get("id", "")),
                "user_id": str(item.get("user_id", "")),
                "email": user_email_map.get(
                    item.get("user_id"), item.get("user_id", "")
                ),
                "timestamp": item.get("timestamp", ""),
                "file_name": item.get("file_name", ""),
                "audio_duration_minutes": float(item.get("audio_duration_minutes", 0))
                if item.get("audio_duration_minutes")
                else 0,
                "prompt_id": str(item.get("prompt_category_id", ""))
                if item.get("prompt_category_id")
                else str(item.get("prompt_id", ""))
                if item.get("prompt_id")
                else None,
                "prompt_name": category_name_map.get(
                    item.get("prompt_category_id") or item.get("prompt_id"),
                    item.get("prompt_category_id")
                    or item.get("prompt_id")
                    or "Unknown",
                ),
            }
            for item in recent_jobs_raw
        ]

        # Calculate active users (last 24 hours) - filter by business units if specified
        active_user_set = set()
        active_users = None
        try:
            coverage = await self.activity_reads.coverage()
            if coverage["status"] == "observed":
                recent_cutoff = datetime.now(UTC) - timedelta(hours=24)
                active_user_set.update(
                    await self.activity_reads.active_user_ids(
                        recent_cutoff.isoformat(), business_unit_ids
                    )
                )
                active_users = len(active_user_set)
        except CosmosHttpResponseError as e:
            self.logger.warning(
                "analytics.active_users_query_failed",
                status_code=e.status_code,
            )
        except ANALYTICS_READ_ERRORS as e:
            self.logger.error(
                "analytics.active_users_query_unexpected_error",
                error=str(e),
                exc_info=True,
            )

        # Calculate total users in the filtered business units
        total_users_count = 0
        try:
            if self.user_counts.is_available():
                total_users_count = await self.user_counts.count_users(
                    business_unit_ids
                )
        except CosmosHttpResponseError as e:
            self.logger.warning(
                "analytics.total_users_query_failed",
                status_code=e.status_code,
            )
        except ANALYTICS_READ_ERRORS as e:
            self.logger.error(
                "analytics.total_users_query_unexpected_error",
                error=str(e),
                exc_info=True,
            )

        return {
            "period_days": days,
            "start_date": start_dt.isoformat(),
            "end_date": end_dt.isoformat(),
            "analytics": {
                "records": records,
                "total_minutes": total_minutes,
                "total_jobs": total_jobs,
                "active_users": active_users,
                "total_users": total_users_count,
                "users": users_list,
                "unique_user_count": len(user_activity),
                "prompts": prompts_list,
                "unique_prompt_count": len(prompt_usage),
                "recent_jobs": recent_jobs,
                "has_historical_data": latest_available_timestamp is not None,
                "latest_available_timestamp": latest_available_timestamp,
            },
        }

    async def get_recent_jobs(
        self, limit: int = 10, prompt_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        if not self._analytics_records_available:
            return results
        try:
            results.extend(
                await self.analytics_reads.list_recent_jobs(
                    limit=limit,
                    prompt_id=prompt_id,
                )
            )
        except CosmosHttpResponseError as e:
            self.logger.warning(
                "analytics.recent_jobs_query_failed",
                limit=limit,
                prompt_id=prompt_id,
                status_code=e.status_code,
            )
            return []
        except ANALYTICS_READ_ERRORS as e:
            self.logger.error(
                "analytics.recent_jobs_query_unexpected_error",
                limit=limit,
                prompt_id=prompt_id,
                error=str(e),
                exc_info=True,
            )
            return []
        return results
