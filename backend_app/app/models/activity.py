"""Public Activity report contracts; London dates are inclusive."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class FeatureEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    feature: str
    stage: Literal["exposed", "attempted", "succeeded", "failed", "cancelled"]
    event_id: str
    action_id: str
    user_id: str
    timestamp: datetime
    job_id: str | None = None
    operation_id: str | None = None
    request_id: str | None = None
    template_id: str | None = None
    source: Literal["recording", "upload", "teams"] | None = None
    initiator: Literal["user", "administrator_recovery"] | None = None
    milestone: str | None = None
    availability: Literal["available", "unavailable"] | None = None


class ReportCoverage(BaseModel):
    collection_started_at: datetime | None = None
    fresh_through: datetime | None = None
    status: Literal["unknown", "observed", "stale"] = "unknown"
    timezone: Literal["Europe/London"] = "Europe/London"
    history_note: str = (
        "First use applies only to retained, observed history. Delivery is best effort."
    )


class FeatureAdoption(BaseModel):
    feature: str
    availability: Literal["observed", "unknown", "unavailable"]
    exposed_users: int | None = None
    successful_users: int | None = None
    total_uses: int | None = None
    repeat_users: int | None = None
    observed_adoption: float | None = None
    stages: dict[str, int] = Field(default_factory=dict)
    milestones: dict[str, int] = Field(default_factory=dict)
    uses_by_source: dict[str, int] = Field(default_factory=dict)
    uses_by_initiator: dict[str, int] = Field(default_factory=dict)


class AdoptionTrend(BaseModel):
    day: date
    successful_users: int
    total_uses: int


class MonthlyUsage(BaseModel):
    month: str
    active_users: int
    newly_observed_users: int
    returning_users: int
    total_uses: int
    complete_month: bool


class CohortReturn(BaseModel):
    months_later: int
    returned_users: int | None
    rate: float | None


class ObservedCohort(BaseModel):
    month: str
    users: int
    returns: list[CohortReturn]


class AdoptionResponse(BaseModel):
    start_date: date
    end_date: date
    coverage: ReportCoverage
    successful_users: int | None
    total_uses: int | None
    features: list[FeatureAdoption]
    trends: list[AdoptionTrend]
    monthly_usage: list[MonthlyUsage] = Field(default_factory=list)
    cohorts: list[ObservedCohort] = Field(default_factory=list)


class ActivityResponse(BaseModel):
    coverage: ReportCoverage
    events: list[FeatureEvent]
    actor_names: dict[str, str] = Field(default_factory=dict)
    next_cursor: str | None = None
