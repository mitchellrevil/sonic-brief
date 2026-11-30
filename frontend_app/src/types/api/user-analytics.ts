/** Analytics projection shared by the user and analytics response contracts. */
export interface UserAnalytics {
  user_id: string;
  period_days: number;
  start_date: string;
  end_date: string;
  analytics: {
    transcription_stats: {
      total_minutes: number;
      total_jobs: number;
      average_job_duration: number;
    };
    activity_stats: {
      jobs_created: number;
      last_activity: string | null;
    };
    usage_patterns: {
      most_active_hours: Array<number>;
      most_used_transcription_method: string | null;
      file_upload_count: number;
      text_input_count: number;
    };
  };
}
