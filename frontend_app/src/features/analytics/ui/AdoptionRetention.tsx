import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { formatCount, formatPercent } from "./activity-presentation";
import type { Adoption } from "../data/activity";

function monthLabel(month: string) {
  return new Date(`${month}-01T12:00:00Z`).toLocaleDateString("en-GB", {
    month: "short",
    year: "2-digit",
    timeZone: "Europe/London",
  });
}

export function AdoptionRetention({ report }: { report: Adoption }) {
  const months = report.monthly_usage ?? [];
  const cohorts = report.cohorts ?? [];
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <section
        className="bg-card min-w-0 rounded-2xl border p-5 sm:p-6"
        aria-label="Monthly adoption"
      >
        <h3 className="font-semibold">Monthly adoption</h3>
        <p className="text-muted-foreground mt-1 text-xs">
          Distinct successful users each month, including people returning after
          an earlier observed month.
        </p>
        {months.length ? (
          <>
            <div
              className="mt-6 h-60"
              role="img"
              aria-label="Monthly newly observed and returning users"
            >
              <ResponsiveContainer
                width="100%"
                height="100%"
                minWidth={0}
                initialDimension={{ width: 400, height: 256 }}
              >
                <BarChart
                  data={months}
                  margin={{ left: -20, right: 4, top: 8, bottom: 0 }}
                  accessibilityLayer
                >
                  <CartesianGrid
                    vertical={false}
                    stroke="var(--border)"
                    strokeDasharray="3 5"
                  />
                  <XAxis
                    dataKey="month"
                    tickFormatter={monthLabel}
                    axisLine={false}
                    tickLine={false}
                    tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                  />
                  <YAxis
                    allowDecimals={false}
                    axisLine={false}
                    tickLine={false}
                    tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                  />
                  <Tooltip
                    contentStyle={{
                      background: "var(--popover)",
                      color: "var(--popover-foreground)",
                      border: "1px solid var(--border)",
                      borderRadius: 12,
                      fontSize: 12,
                    }}
                    labelFormatter={(label) =>
                      `${monthLabel(String(label))}${months.find((month) => month.month === label)?.complete_month ? "" : " · partial month"}`
                    }
                  />
                  <Bar
                    dataKey="newly_observed_users"
                    name="Newly observed users"
                    fill="var(--chart-2)"
                    stackId="users"
                    maxBarSize={32}
                    isAnimationActive={false}
                  />
                  <Bar
                    dataKey="returning_users"
                    name="Returning users"
                    fill="var(--chart-1)"
                    stackId="users"
                    radius={[4, 4, 0, 0]}
                    maxBarSize={32}
                    isAnimationActive={false}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
            <div className="text-muted-foreground mt-3 flex flex-wrap gap-4 text-xs">
              <span>
                <span className="bg-chart-2 mr-1.5 inline-block h-2 w-2 rounded-full" />
                Newly observed
              </span>
              <span>
                <span className="bg-chart-1 mr-1.5 inline-block h-2 w-2 rounded-full" />
                Returning
              </span>
            </div>
            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="text-muted-foreground">
                  <tr>
                    <th className="py-2 font-medium">Month</th>
                    <th className="font-medium">Active users</th>
                    <th className="font-medium">Returning</th>
                    <th className="font-medium">Successful uses</th>
                  </tr>
                </thead>
                <tbody>
                  {months.map((month) => (
                    <tr key={month.month} className="border-t">
                      <td className="py-2">
                        {monthLabel(month.month)}
                        {!month.complete_month && (
                          <span className="text-muted-foreground ml-2">
                            partial
                          </span>
                        )}
                      </td>
                      <td>{formatCount(month.active_users)}</td>
                      <td>{formatCount(month.returning_users)}</td>
                      <td>{formatCount(month.total_uses)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <div className="text-muted-foreground flex h-60 items-center justify-center text-sm">
            {report.monthly_usage === undefined
              ? "Monthly adoption reporting is not available yet."
              : "No monthly usage observed yet."}
          </div>
        )}
      </section>
      <section
        className="bg-card min-w-0 rounded-2xl border p-5 sm:p-6"
        aria-label="Observed retention"
      >
        <h3 className="font-semibold">Do people come back?</h3>
        <p className="text-muted-foreground mt-1 text-xs">
          People grouped by their first successful use observed in the selected
          scope and window.
        </p>
        <div className="mt-6 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="text-muted-foreground">
              <tr>
                <th className="pb-3 font-medium">First observed</th>
                <th className="pb-3 font-medium">Users</th>
                {[1, 2, 3].map((offset) => (
                  <th key={offset} className="pb-3 text-center font-medium">
                    Month +{offset}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {cohorts.slice(-6).map((cohort) => (
                <tr key={cohort.month} className="border-t">
                  <td className="py-4">{monthLabel(cohort.month)}</td>
                  <td>{formatCount(cohort.users)}</td>
                  {cohort.returns.map((result) => (
                    <td
                      key={result.months_later}
                      className="px-1 py-2 text-center"
                    >
                      <span
                        className="block rounded-md px-2 py-3 tabular-nums"
                        style={
                          result.rate === null
                            ? undefined
                            : {
                                background: `color-mix(in oklch, var(--chart-1) ${Math.round(8 + result.rate * 22)}%, transparent)`,
                              }
                        }
                      >
                        {result.rate === null ? (
                          <span className="text-muted-foreground">
                            Not yet measured
                          </span>
                        ) : (
                          <>
                            <strong className="font-semibold">
                              {formatPercent(result.rate)}
                            </strong>
                            <span className="text-muted-foreground mt-1 block text-[10px]">
                              {result.returned_users} returned
                            </span>
                          </>
                        )}
                      </span>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!cohorts.length && (
          <p className="text-muted-foreground py-10 text-center text-sm">
            {report.cohorts === undefined
              ? "Retention reporting is not available yet."
              : "Not enough observed history to measure retention."}
          </p>
        )}
        <p className="text-muted-foreground mt-5 text-xs leading-relaxed">
          A return is a successful use in a later calendar month, not
          uninterrupted use. Only complete, observed months are measured.
          Optional features can have different usage cycles. Extend the date
          window to study longer-term patterns; this is not a signup cohort.
        </p>
      </section>
    </div>
  );
}
