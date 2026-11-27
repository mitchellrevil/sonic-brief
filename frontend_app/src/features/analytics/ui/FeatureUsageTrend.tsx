import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { getAdoption } from "../data/activity";
import {
  activityTrend,
  featureLabel,
  formatCount,
  formatDay,
} from "./activity-presentation";
import type { ActivityFilters } from "../data/activity";
import type { Feature } from "@/lib/telemetry";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";

export function FeatureUsageTrend({
  feature,
  filters,
}: {
  feature: Feature;
  filters: ActivityFilters;
}) {
  const [metric, setMetric] = useState<"users" | "uses">("users");
  const scopedFilters = { ...filters, feature };
  const trend = useQuery({
    queryKey: ["activity-adoption", scopedFilters],
    queryFn: () => getAdoption(scopedFilters),
    staleTime: 60000,
  });
  const report = trend.data;
  const label = metric === "users" ? "Users" : "Uses";
  return (
    <section
      aria-label={`${featureLabel(feature)} usage over time`}
      className="mt-5 min-w-0 space-y-3 border-t pt-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h4 className="text-sm font-medium">
          {featureLabel(feature)} over time
        </h4>
        <div className="flex gap-1" role="group" aria-label="Trend measure">
          {(["users", "uses"] as const).map((value) => (
            <Button
              key={value}
              size="sm"
              variant={metric === value ? "secondary" : "ghost"}
              aria-pressed={metric === value}
              onClick={() => setMetric(value)}
              className="h-7 text-xs"
            >
              {value === "users" ? "Users" : "Uses"}
            </Button>
          ))}
        </div>
      </div>
      {trend.isLoading && <Skeleton className="h-52 w-full" />}
      {trend.isError && (
        <p role="alert" className="text-sm">
          Usage over time could not be loaded.{" "}
          <Button variant="link" onClick={() => trend.refetch()}>
            Try again
          </Button>
        </p>
      )}
      {report &&
        !trend.isError &&
        (report.trends.length ? (
          <>
            <div
              role="img"
              aria-label={`Daily ${metric} for ${featureLabel(feature)}`}
              className="h-52 w-full min-w-0"
            >
              <ResponsiveContainer
                width="100%"
                height="100%"
                minWidth={0}
                initialDimension={{ width: 400, height: 208 }}
              >
                <LineChart
                  data={activityTrend(report)}
                  margin={{ left: -20, right: 12, top: 10, bottom: 0 }}
                  accessibilityLayer
                >
                  <CartesianGrid
                    vertical={false}
                    stroke="var(--border)"
                    strokeDasharray="3 3"
                  />
                  <XAxis
                    dataKey="day"
                    tickFormatter={formatDay}
                    tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                    minTickGap={35}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    allowDecimals={false}
                    tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    labelFormatter={(day) => formatDay(String(day))}
                    formatter={(value) => [formatCount(Number(value)), label]}
                    contentStyle={{
                      background: "var(--popover)",
                      color: "var(--popover-foreground)",
                      border: "1px solid var(--border)",
                      fontSize: 12,
                    }}
                  />
                  <Line
                    name={label}
                    type="linear"
                    dataKey={metric}
                    stroke="var(--chart-1)"
                    strokeWidth={2}
                    dot={{ r: 2 }}
                    connectNulls={false}
                    isAnimationActive={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
            <p className="text-muted-foreground text-xs">
              {metric === "users"
                ? "Unique users per day; the period total counts each user once."
                : "Successful uses per day."}{" "}
              Gaps mean no recorded successes, not confirmed zero usage.
            </p>
          </>
        ) : (
          <p className="text-muted-foreground py-4 text-sm">
            No daily usage data for this feature in the selected period.
          </p>
        ))}
    </section>
  );
}
