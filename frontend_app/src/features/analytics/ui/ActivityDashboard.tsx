import { Fragment, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowDownUp,
  ChevronDown,
  ChevronRight,
  Filter,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { getAdoption } from "../data/activity";
import {
  featureLabel,
  formatCount,
  formatTimestamp,
  londonDate,
} from "./activity-presentation";
import { usageDefinition, usageDetails, usageGroups } from "./activity-usage";
import { FeatureUsageTrend } from "./FeatureUsageTrend";
import type { Feature } from "@/lib/telemetry";
import type { ActivityFilters } from "../data/activity";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { UserSelect } from "@/features/users/selection";
import { features } from "@/lib/telemetry";
import { useTemplates } from "@/shared/data/templates";


export { featureLabel } from "./activity-presentation";

type DashboardProps = {
  days?: number;
  businessUnitId?: string | null;
  isAdmin?: boolean;
  userId?: string;
};

export function ActivityDashboard({ days = 30, ...props }: DashboardProps) {
  // Period and user changes start a fresh exploration rather than retaining stale filters.
  return (
    <ActivityExplorer
      key={`${days}:${props.businessUnitId ?? "all"}:${props.userId ?? "all"}`}
      days={days}
      {...props}
    />
  );
}

function ActivityExplorer({
  days = 30,
  businessUnitId,
  isAdmin = false,
  userId,
}: DashboardProps) {
  const [feature, setFeature] = useState<Feature | "">("");
  const [start, setStart] = useState(londonDate(days - 1));
  const [end, setEnd] = useState(londonDate());
  const [selectedUser, setSelectedUser] = useState("all");
  const [templateId, setTemplateId] = useState("");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<"uses" | "users">("users");
  const [expanded, setExpanded] = useState<Feature | null>(null);
  const [showRepeat, setShowRepeat] = useState(false);
  const templates = useTemplates("runtime");
  const filters: ActivityFilters = {
    start_date: start,
    end_date: end,
    feature: feature || undefined,
    business_unit_id: businessUnitId || undefined,
    template_id: templateId || undefined,
    user_id: userId ?? (selectedUser === "all" ? undefined : selectedUser),
  };
  const validWindow =
    start <= end &&
    start >= londonDate(364) &&
    end <= londonDate() &&
    !!start &&
    !!end;
  const adoption = useQuery({
    queryKey: ["activity-adoption", filters],
    queryFn: () => getAdoption(filters),
    enabled: validWindow,
    staleTime: 60000,
  });
  const report = adoption.data;
  const coverage = report?.coverage;
  const rows = [...(report?.features ?? [])]
    .filter((row) =>
      featureLabel(row.feature).toLowerCase().includes(search.toLowerCase()),
    )
    .sort((a, b) => {
      const metric = sort === "users" ? "successful_users" : "total_uses";
      return (
        (b[metric] ?? -1) - (a[metric] ?? -1) ||
        featureLabel(a.feature).localeCompare(featureLabel(b.feature))
      );
    });
  const clearFilters = () => {
    setFeature("");
    setSelectedUser("all");
    setTemplateId("");
    setStart(londonDate(days - 1));
    setEnd(londonDate());
    setSearch("");
    setExpanded(null);
  };
  const narrow =
    !!feature ||
    selectedUser !== "all" ||
    !!templateId ||
    start !== londonDate(days - 1) ||
    end !== londonDate();

  return (
    <section className="space-y-5" aria-label="Feature usage">
      <div className="space-y-3 py-1">
        <div className="grid grid-cols-2 items-end gap-3 sm:flex sm:flex-wrap">
          <Filter className="text-muted-foreground mb-2.5 hidden h-4 w-4 sm:block" />
          <label className="text-muted-foreground min-w-0 text-xs">
            From
            <Input
              aria-label="Activity start date"
              type="date"
              min={londonDate(364)}
              max={end}
              value={start}
              onChange={(event) => setStart(event.target.value)}
              className="text-foreground bg-background mt-1 h-9 w-full text-xs sm:w-36"
            />
          </label>
          <label className="text-muted-foreground min-w-0 text-xs">
            To
            <Input
              aria-label="Activity end date"
              type="date"
              min={start}
              max={londonDate()}
              value={end}
              onChange={(event) => setEnd(event.target.value)}
              className="text-foreground bg-background mt-1 h-9 w-full text-xs sm:w-36"
            />
          </label>
          <label className="text-muted-foreground col-span-2 min-w-0 text-xs sm:flex-1">
            Feature
            <select
              aria-label="Activity feature"
              value={feature}
              onChange={(event) =>
                setFeature(event.target.value as Feature | "")
              }
              className="border-input bg-background text-foreground mt-1 block h-9 w-full min-w-0 rounded-md border px-2 text-xs sm:min-w-40"
            >
              <option value="">All features</option>
              {features.map((value) => (
                <option key={value} value={value}>
                  {featureLabel(value)}
                </option>
              ))}
            </select>
          </label>
          <label className="text-muted-foreground col-span-2 min-w-0 text-xs sm:flex-1">
            Template
            <select
              aria-label="Activity template"
              value={templateId}
              onChange={(event) => setTemplateId(event.target.value)}
              className="border-input bg-background text-foreground mt-1 block h-9 w-full min-w-0 rounded-md border px-2 text-xs sm:min-w-36"
            >
              <option value="">All templates</option>
              {templates.templates
                .filter(
                  (template) =>
                    !businessUnitId ||
                    template.business_unit_id === businessUnitId,
                )
                .map((template) => (
                  <option key={template.id} value={template.id}>
                    {template.name}
                  </option>
                ))}
            </select>
          </label>
          {isAdmin && !userId && (
            <div className="col-span-2 min-w-0 sm:flex-1">
              <span className="text-muted-foreground mb-1 block text-xs">
                User
              </span>
              <UserSelect
                value={selectedUser}
                onValueChange={setSelectedUser}
                placeholder="Explore a user"
                allOptionLabel="All users"
                ariaLabel="Activity user"
                className="h-9 w-full min-w-0 text-xs sm:min-w-36"
              />
            </div>
          )}
        </div>
        {narrow && (
          <div className="flex flex-wrap items-center gap-2 border-t pt-3">
            <span className="text-muted-foreground text-xs">Exploring</span>
            {feature && (
              <Badge variant="secondary" className="gap-2 font-normal">
                {featureLabel(feature)}
                <button
                  aria-label="Clear feature filter"
                  onClick={() => setFeature("")}
                >
                  <X className="h-3 w-3" />
                </button>
              </Badge>
            )}
            {selectedUser !== "all" && (
              <Badge variant="secondary" className="gap-2 font-normal">
                Individual user
                <button
                  aria-label="Clear user filter"
                  onClick={() => setSelectedUser("all")}
                >
                  <X className="h-3 w-3" />
                </button>
              </Badge>
            )}
            <Button
              variant="ghost"
              size="sm"
              className="ml-auto h-6 text-xs"
              onClick={clearFilters}
            >
              Reset exploration
            </Button>
          </div>
        )}
      </div>
      {!validWindow && (
        <p role="alert" className="text-sm">
          Choose a date window within the last 365 London calendar days.
        </p>
      )}
      {adoption.isError && (
        <div
          role="alert"
          className="border-destructive/30 bg-destructive/5 rounded-xl border p-5 text-sm"
        >
          Feature analytics could not be loaded.{" "}
          <Button variant="link" onClick={() => adoption.refetch()}>
            Try again
          </Button>
        </div>
      )}
      {adoption.isLoading && <Skeleton className="h-64 w-full rounded-md" />}
      {report && validWindow && !adoption.isError && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="font-semibold">Feature usage</h3>
            <div className="flex flex-wrap items-center gap-3">
              <label className="text-muted-foreground flex items-center gap-2 text-xs">
                <input
                  type="checkbox"
                  checked={showRepeat}
                  onChange={(event) => setShowRepeat(event.target.checked)}
                />
                Show users on multiple days
              </label>
              <div className="relative">
                <Search className="text-muted-foreground absolute top-2.5 left-2.5 h-3.5 w-3.5" />
                <Input
                  aria-label="Search features"
                  placeholder="Find feature"
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                  className="h-8 w-36 pl-8 text-xs"
                />
              </div>
              <label className="flex items-center gap-1.5">
                <ArrowDownUp className="text-muted-foreground h-3.5 w-3.5" />
                <select
                  aria-label="Sort features"
                  value={sort}
                  onChange={(event) =>
                    setSort(event.target.value as "users" | "uses")
                  }
                  className="bg-background h-8 rounded-md border px-2 text-xs"
                >
                  <option value="users">Users</option>
                  <option value="uses">Uses</option>
                </select>
              </label>
            </div>
          </div>
          <div className="overflow-x-auto rounded-md border">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">
                Feature usage within the selected dates and scope
              </caption>
              <thead className="bg-muted/40 text-muted-foreground">
                <tr>
                  <th scope="col" className="px-4 py-3 font-medium">
                    Feature
                  </th>
                  <th
                    scope="col"
                    title="Distinct users who successfully used the feature during the selected period"
                    className="px-4 py-3 text-right font-medium"
                  >
                    Users
                  </th>
                  <th
                    scope="col"
                    title="Successful uses; expand a feature for its definition"
                    className="px-4 py-3 text-right font-medium"
                  >
                    Uses
                  </th>
                  {showRepeat && (
                    <th
                      scope="col"
                      title="Users with successful uses on at least two London calendar dates"
                      className="px-4 py-3 text-right font-medium"
                    >
                      Users on multiple days
                    </th>
                  )}
                </tr>
              </thead>
              {usageGroups.map((group) => {
                const groupRows = rows.filter((row) =>
                  group.features.includes(row.feature),
                );
                if (!groupRows.length) return null;
                return (
                  <tbody key={group.name} className="divide-y">
                    <tr className="bg-muted/20">
                      <th
                        scope="rowgroup"
                        colSpan={showRepeat ? 4 : 3}
                        className="text-muted-foreground px-4 py-2 text-xs font-medium"
                      >
                        {group.name}
                      </th>
                    </tr>
                    {groupRows.map((row) => {
                      const open = expanded === row.feature;
                      const observed = row.availability === "observed";
                      const details = usageDetails(row);
                      return (
                        <Fragment key={row.feature}>
                          <tr className="hover:bg-muted/20">
                            <th scope="row" className="px-4 py-3 font-medium">
                              <button
                                aria-expanded={open}
                                aria-controls={`usage-${row.feature}`}
                                disabled={!observed}
                                onClick={() =>
                                  setExpanded(open ? null : row.feature)
                                }
                                className="flex items-center gap-2 text-left disabled:cursor-default"
                              >
                                {open ? (
                                  <ChevronDown
                                    aria-hidden="true"
                                    className="h-4 w-4 shrink-0"
                                  />
                                ) : (
                                  <ChevronRight
                                    aria-hidden="true"
                                    className="h-4 w-4 shrink-0"
                                  />
                                )}
                                {featureLabel(row.feature)}
                              </button>
                              {!observed && (
                                <span className="text-muted-foreground mt-1 block pl-6 text-xs font-normal">
                                  {row.availability === "unavailable"
                                    ? "Unavailable"
                                    : "No usage data"}
                                </span>
                              )}
                            </th>
                            <td className="px-4 py-3 text-right tabular-nums">
                              {observed
                                ? formatCount(row.successful_users)
                                : "\u2014"}
                            </td>
                            <td className="px-4 py-3 text-right tabular-nums">
                              {observed
                                ? formatCount(row.total_uses)
                                : "\u2014"}
                            </td>
                            {showRepeat && (
                              <td className="px-4 py-3 text-right tabular-nums">
                                {observed
                                  ? formatCount(row.repeat_users)
                                  : "\u2014"}
                              </td>
                            )}
                          </tr>
                          {open && observed && (
                            <tr id={`usage-${row.feature}`}>
                              <td
                                colSpan={showRepeat ? 4 : 3}
                                className="bg-muted/10 px-4 py-4 sm:pl-10"
                              >
                                <p className="text-muted-foreground text-xs">
                                  One use: {usageDefinition(row.feature)}
                                </p>
                                {details.length > 0 && (
                                  <dl className="mt-3 max-w-lg space-y-2 text-xs">
                                    {details.map(({ label, count }) => (
                                      <div
                                        key={label}
                                        className="flex justify-between gap-4"
                                      >
                                        <dt>{label}</dt>
                                        <dd className="tabular-nums">
                                          {formatCount(count)}
                                        </dd>
                                      </div>
                                    ))}
                                  </dl>
                                )}
                                <FeatureUsageTrend
                                  feature={row.feature}
                                  filters={filters}
                                />
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                );
              })}
            </table>
            {rows.length === 0 && (
              <p className="text-muted-foreground px-4 py-8 text-sm">
                No matching features.
              </p>
            )}
          </div>
        </div>
      )}
      <div className="text-muted-foreground flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
        <span>
          Collection started {formatTimestamp(coverage?.collection_started_at)}
        </span>
        <span>Fresh through {formatTimestamp(coverage?.fresh_through)}</span>
        <span>
          {coverage?.status === "observed"
            ? "Collection active"
            : coverage?.status === "stale"
              ? "Collection delayed"
              : "Coverage unknown"}{" "}
          · Europe/London
        </span>
        <Button
          size="icon"
          variant="ghost"
          className="h-6 w-6"
          aria-label="Refresh activity"
          disabled={adoption.isFetching || !validWindow}
          onClick={() => adoption.refetch()}
        >
          <RefreshCw
            className={`h-3 w-3 ${adoption.isFetching ? "animate-spin" : ""}`}
          />
        </Button>
      </div>
      <p className="text-muted-foreground text-xs">
        Users are distinct within the selected period. Uses count successful
        outcomes; administrator recovery is excluded. Missing usage data is not
        zero.
      </p>
    </section>
  );
}
