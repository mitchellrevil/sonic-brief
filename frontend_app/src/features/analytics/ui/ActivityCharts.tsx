import { useId, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import {
  activityTrend,
  featureLabel,
  formatCount,
  formatDay,
  recordedOutcomes,
} from "./activity-presentation";
import type { Adoption } from "../data/activity";
import type { Feature } from "@/lib/telemetry";
import { Button } from "@/components/ui/button";

const tooltipStyle = {
  background: "var(--popover)",
  border: "1px solid var(--border)",
  borderRadius: 12,
  color: "var(--popover-foreground)",
  fontSize: 12,
};
const axisStyle = { fill: "var(--muted-foreground)", fontSize: 11 };

export function UsageTrendChart({
  report,
  onDay,
}: {
  report: Adoption;
  onDay: (day: string) => void;
}) {
  const [metric, setMetric] = useState<"uses" | "users">("uses");
  const gradient = useId().replaceAll(":", "");
  const points = activityTrend(report);
  const hasPoints = report.trends.length > 0;
  return (
    <div>
      <div className="mb-6 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="font-semibold">Activity over time</h3>
          <p className="text-muted-foreground mt-1 text-xs">
            Select a day to investigate. Gaps indicate no observed successes.
          </p>
        </div>
        <div
          className="bg-muted inline-flex rounded-lg p-1"
          aria-label="Trend measure"
        >
          {(["uses", "users"] as const).map((value) => (
            <Button
              key={value}
              size="sm"
              variant={metric === value ? "secondary" : "ghost"}
              aria-pressed={metric === value}
              onClick={() => setMetric(value)}
              className="h-7 text-xs"
            >
              {value === "uses" ? "Successful uses" : "Successful users"}
            </Button>
          ))}
        </div>
      </div>
      {hasPoints ? (
        <div
          className="h-64 min-w-0"
          role="img"
          aria-label={`Daily successful ${metric}; select a date using the date filters for keyboard access`}
        >
          <ResponsiveContainer
            width="100%"
            height="100%"
            minWidth={0}
            initialDimension={{ width: 400, height: 256 }}
          >
            <AreaChart
              data={points}
              margin={{ left: -18, right: 12, top: 12, bottom: 0 }}
              onClick={(state) => {
                if (typeof state.activeLabel === "string")
                  onDay(state.activeLabel);
              }}
              accessibilityLayer
            >
              <defs>
                <linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
                  <stop
                    offset="0%"
                    stopColor="var(--chart-1)"
                    stopOpacity={0.3}
                  />
                  <stop
                    offset="95%"
                    stopColor="var(--chart-1)"
                    stopOpacity={0.02}
                  />
                </linearGradient>
              </defs>
              <CartesianGrid
                stroke="var(--border)"
                vertical={false}
                strokeDasharray="3 5"
              />
              <XAxis
                dataKey="day"
                tickFormatter={formatDay}
                tick={axisStyle}
                axisLine={false}
                tickLine={false}
                minTickGap={35}
              />
              <YAxis
                tick={axisStyle}
                axisLine={false}
                tickLine={false}
                allowDecimals={false}
              />
              <Tooltip
                contentStyle={tooltipStyle}
                labelFormatter={(label) => formatDay(String(label))}
                formatter={(value) => [
                  formatCount(Number(value)),
                  metric === "uses" ? "Successful uses" : "Successful users",
                ]}
              />
              <Area
                type="monotone"
                dataKey={metric}
                stroke="var(--chart-1)"
                strokeWidth={2.5}
                fill={`url(#${gradient})`}
                connectNulls={false}
                dot={{ r: 3, fill: "var(--chart-1)", strokeWidth: 0 }}
                activeDot={{
                  r: 6,
                  strokeWidth: 3,
                  stroke: "var(--background)",
                }}
                isAnimationActive={false}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      ) : (
        <ChartEmpty label="No successful activity observed in this window" />
      )}
    </div>
  );
}

export function FeatureAdoptionChart({
  report,
  onFeature,
}: {
  report: Adoption;
  onFeature: (feature: Feature) => void;
}) {
  const rows = report.features
    .filter((row) => row.availability === "observed")
    .sort((a, b) => (b.successful_users ?? 0) - (a.successful_users ?? 0))
    .slice(0, 8)
    .map((row) => ({ ...row, label: featureLabel(row.feature) }));
  return (
    <div>
      <h3 className="font-semibold">Feature reach</h3>
      <p className="text-muted-foreground mt-1 mb-5 text-xs">
        Successful users compared with users who saw the feature.
      </p>
      {rows.length ? (
        <div
          className="h-64 min-w-0"
          role="img"
          aria-label="Feature reach comparison; the feature table also provides keyboard drill-down"
        >
          <ResponsiveContainer
            width="100%"
            height="100%"
            minWidth={0}
            initialDimension={{ width: 400, height: 256 }}
          >
            <BarChart
              data={rows}
              layout="vertical"
              margin={{ left: 0, right: 16, top: 0, bottom: 0 }}
              barGap={3}
              accessibilityLayer
            >
              <CartesianGrid
                stroke="var(--border)"
                horizontal={false}
                strokeDasharray="3 5"
              />
              <XAxis
                type="number"
                tick={axisStyle}
                axisLine={false}
                tickLine={false}
                allowDecimals={false}
              />
              <YAxis
                type="category"
                dataKey="label"
                width={125}
                tick={axisStyle}
                axisLine={false}
                tickLine={false}
              />
              <Tooltip
                contentStyle={tooltipStyle}
                cursor={{ fill: "var(--muted)", opacity: 0.5 }}
              />
              <Bar
                dataKey="exposed_users"
                isAnimationActive={false}
                name="Exposed users"
                fill="var(--chart-2)"
                fillOpacity={0.3}
                radius={[0, 4, 4, 0]}
                maxBarSize={10}
                onClick={(_row, index) => onFeature(rows[index].feature)}
              />
              <Bar
                dataKey="successful_users"
                isAnimationActive={false}
                name="Successful users"
                fill="var(--chart-1)"
                radius={[0, 4, 4, 0]}
                maxBarSize={10}
                onClick={(_row, index) => onFeature(rows[index].feature)}
              />
            </BarChart>
          </ResponsiveContainer>
        </div>
      ) : (
        <ChartEmpty label="Feature reach is not yet observed" />
      )}
      <div className="text-muted-foreground mt-2 flex justify-end gap-4 text-xs">
        <span>
          <span className="bg-chart-2 mr-1.5 inline-block h-2 w-2 rounded-full opacity-40" />
          Exposed
        </span>
        <span>
          <span className="bg-chart-1 mr-1.5 inline-block h-2 w-2 rounded-full" />
          Successful
        </span>
      </div>
    </div>
  );
}

export function OutcomeChart({ report }: { report: Adoption }) {
  const outcomes = recordedOutcomes(report);
  const total = outcomes.reduce((sum, outcome) => sum + outcome.count, 0);
  return (
    <div>
      <h3 className="font-semibold">Recorded outcomes</h3>
      <p className="text-muted-foreground mt-1 text-xs">
        Milestones, including queue and completion events.
      </p>
      {total ? (
        <div
          className="relative mx-auto h-48 w-full max-w-64"
          role="img"
          aria-label={outcomes
            .map((outcome) => `${outcome.label}: ${outcome.count}`)
            .join(", ")}
        >
          <ResponsiveContainer
            width="100%"
            height="100%"
            minWidth={0}
            initialDimension={{ width: 400, height: 256 }}
          >
            <PieChart accessibilityLayer>
              <Pie
                data={outcomes.filter((outcome) => outcome.count)}
                dataKey="count"
                nameKey="label"
                innerRadius={58}
                outerRadius={78}
                paddingAngle={3}
                stroke="none"
                isAnimationActive={false}
              >
                {outcomes
                  .filter((outcome) => outcome.count)
                  .map((outcome) => (
                    <Cell key={outcome.stage} fill={outcome.color} />
                  ))}
              </Pie>
              <Tooltip contentStyle={tooltipStyle} />
            </PieChart>
          </ResponsiveContainer>
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
            <strong className="text-2xl tabular-nums">
              {formatCount(total)}
            </strong>
            <span className="text-muted-foreground text-xs">milestones</span>
          </div>
        </div>
      ) : (
        <ChartEmpty label="No outcomes observed" />
      )}
      <div className="mt-2 space-y-2">
        {outcomes.map((outcome) => (
          <div
            key={outcome.stage}
            className="flex items-center justify-between text-xs"
          >
            <span className="text-muted-foreground flex items-center gap-2">
              <span
                className="h-2 w-2 rounded-full"
                style={{ background: outcome.color }}
              />
              {outcome.label}
            </span>
            <span className="tabular-nums">
              {total ? formatCount(outcome.count) : "Unknown"}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

function ChartEmpty({ label }: { label: string }) {
  return (
    <div className="text-muted-foreground bg-muted/20 flex h-64 items-center justify-center rounded-xl border border-dashed px-6 text-center text-sm">
      {label}
    </div>
  );
}
