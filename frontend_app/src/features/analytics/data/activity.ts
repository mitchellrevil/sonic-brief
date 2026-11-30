import type { Feature, Stage } from "@/lib/telemetry";
import { httpClient } from "@/shared/api/client/httpClient";

export type Coverage = {
  collection_started_at: string | null;
  fresh_through: string | null;
  status: "unknown" | "observed" | "stale";
  history_note: string;
};
export type Adoption = {
  start_date: string;
  end_date: string;
  coverage: Coverage;
  successful_users: number | null;
  total_uses: number | null;
  features: Array<{
    feature: Feature;
    availability: "observed" | "unknown" | "unavailable";
    exposed_users: number | null;
    successful_users: number | null;
    total_uses: number | null;
    repeat_users: number | null;
    observed_adoption: number | null;
    stages: Partial<Record<Stage, number>>;
    milestones: Partial<Record<string, number>>;
    uses_by_source: Record<string, number>;
    uses_by_initiator: Record<string, number>;
  }>;
  trends: Array<{ day: string; successful_users: number; total_uses: number }>;
  monthly_usage?: Array<{
    month: string;
    active_users: number;
    newly_observed_users: number;
    returning_users: number;
    total_uses: number;
    complete_month: boolean;
  }>;
  cohorts?: Array<{
    month: string;
    users: number;
    returns: Array<{
      months_later: number;
      returned_users: number | null;
      rate: number | null;
    }>;
  }>;
};
export type Activity = {
  coverage: Coverage;
  actor_names: Partial<Record<string, string>>;
  events: Array<{
    feature: Feature;
    stage: Stage;
    event_id: string;
    action_id: string;
    user_id: string;
    timestamp: string;
    milestone?: string;
    source?: string;
    initiator?: string;
    job_id?: string;
    operation_id?: string;
  }>;
  next_cursor: string | null;
};
export type ActivityFilters = {
  start_date?: string;
  end_date?: string;
  feature?: Feature;
  business_unit_id?: string;
  template_id?: string;
  user_id?: string;
  cursor?: string;
};

export async function getAdoption(filters: ActivityFilters): Promise<Adoption> {
  const { cursor: _cursor, ...adoptionFilters } = filters;
  return (
    await httpClient.get("/api/v1/analytics/adoption", {
      params: adoptionFilters,
    })
  ).data;
}
export async function getActivity(filters: ActivityFilters): Promise<Activity> {
  return (
    await httpClient.get("/api/v1/analytics/activity", { params: filters })
  ).data;
}
