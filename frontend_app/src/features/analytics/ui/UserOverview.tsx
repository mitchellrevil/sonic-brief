import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Activity, Clock, FileAudio, Loader2 } from "lucide-react";
import type { UserAnalyticsResponse } from "@/features/analytics/data/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  getUserAnalytics,
  getUserMinutes,
} from "@/features/analytics/data/api";
import { ActivityDashboard } from "@/features/analytics/ui/ActivityDashboard";

interface UserOverviewProps {
  userId: string;
}

export function UserOverview({ userId }: UserOverviewProps) {
  const [scopeDays, setScopeDays] = useState<string>("30");

  const { data: analytics, isLoading: analyticsLoading } = useQuery<UserAnalyticsResponse>({
    queryKey: ["user-analytics", userId, scopeDays],
    queryFn: () => getUserAnalytics(userId, parseInt(scopeDays)),
  });

  const { data: minutes, isLoading: minutesLoading } = useQuery({
    queryKey: ["user-minutes", userId, scopeDays],
    queryFn: () => getUserMinutes(userId, parseInt(scopeDays)),
  });

  const isLoading = analyticsLoading || minutesLoading;

  const formatDuration = (minutesValue: number) => {
    if (!minutesValue || isNaN(minutesValue) || minutesValue === 0) return `0m`;
    if (minutesValue < 1) {
      const secs = Math.round(minutesValue * 60);
      return `${secs}s`;
    }
    const roundedMinutes = Math.floor(minutesValue);
    if (roundedMinutes < 60) {
      return `${roundedMinutes}m`;
    }
    const hours = Math.floor(roundedMinutes / 60);
    const remainingMinutes = roundedMinutes % 60;
    return `${hours}h ${remainingMinutes}m`;
  };

  // Derived stats (defensive: guard against missing analytics/transcription_stats)
  const totalMinutes = minutes
    ? minutes.total_minutes
    : (analytics?.analytics?.transcription_stats?.total_minutes ?? 0);
  const totalJobs = minutes
    ? minutes.total_records
    : (analytics?.analytics?.transcription_stats?.total_jobs ?? 0);
  const avgDuration = totalJobs > 0 ? totalMinutes / totalJobs : 0;

  return (
    <div className="space-y-4">
      <div className="flex justify-start sm:justify-end">
        <Select value={scopeDays} onValueChange={setScopeDays}>
          <SelectTrigger className="w-full sm:w-[180px]">
            <SelectValue placeholder="Select period" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="1">Today (London)</SelectItem>
            <SelectItem value="7">Last 7 Days</SelectItem>
            <SelectItem value="30">Last 30 Days</SelectItem>
            <SelectItem value="180">Last 6 Months</SelectItem>
            <SelectItem value="365">Last 12 Months</SelectItem>
          </SelectContent>
        </Select>
      </div>

      <Tabs defaultValue="activity" className="space-y-5">
        <TabsList className="h-auto rounded-xl border p-1">
          <TabsTrigger value="activity" className="px-4 py-2">
            Feature activity
          </TabsTrigger>
          <TabsTrigger value="transcription" className="px-4 py-2">
            Transcription
          </TabsTrigger>
        </TabsList>
        <TabsContent value="activity">
          <ActivityDashboard
            userId={userId}
            days={parseInt(scopeDays)}
            isAdmin
          />
        </TabsContent>
        <TabsContent value="transcription">
          <div className="grid gap-4 md:grid-cols-3">
            <Card>
              <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
                <CardTitle className="text-sm font-medium">
                  Total Transcription Time
                </CardTitle>
                <Clock className="text-muted-foreground h-4 w-4" />
              </CardHeader>
              <CardContent>
                {isLoading ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <div className="text-2xl font-bold">
                    {formatDuration(totalMinutes)}
                  </div>
                )}
                <p className="text-muted-foreground text-xs">
                  In the selected period
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
                <CardTitle className="text-sm font-medium">
                  Total Jobs
                </CardTitle>
                <FileAudio className="text-muted-foreground h-4 w-4" />
              </CardHeader>
              <CardContent>
                {isLoading ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <div className="text-2xl font-bold">{totalJobs}</div>
                )}
                <p className="text-muted-foreground text-xs">Processed files</p>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
                <CardTitle className="text-sm font-medium">
                  Avg. Job Duration
                </CardTitle>
                <Activity className="text-muted-foreground h-4 w-4" />
              </CardHeader>
              <CardContent>
                {isLoading ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <div className="text-2xl font-bold">
                    {formatDuration(avgDuration)}
                  </div>
                )}
                <p className="text-muted-foreground text-xs">
                  Average length per file
                </p>
              </CardContent>
            </Card>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
