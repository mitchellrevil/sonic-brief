export type TemplateView = "runtime" | "management";
export type PromptVisibility = "all" | "only_editors" | "nobody";
export type PromptMetadata = { development?: boolean; test?: boolean };

export interface Folder {
  id: string;
  name: string;
  created_at: number;
  updated_at: number;
  parent_id?: string | null;
  business_unit_id?: string | null;
  is_business_unit: boolean;
}

export interface PromptTemplate {
  transcription_phrases?: Array<string>;
  id: string;
  name: string;
  folder_id: string;
  prompts: Record<string, string>;
  pre_session_talking_points: Array<any>;
  in_session_talking_points: Array<any>;
  created_at: number;
  updated_at: number;
  updated_by_user_id?: string | null;
  updated_by_display_name?: string | null;
  business_unit_id?: string | null;
  analysis_model?: string | null;
  analysis_reasoning?: string | null;
  analysis_verbosity?: string | null;
  analysis_provider?: string | null;
  provider_parameters?: Record<string, any> | null;
  analysis_workflow: "standard" | "structured_review";
  visibility: PromptVisibility;
  visible_to_user_ids?: Array<string> | null;
  speaker_identification_enabled: boolean;
  prompt_metadata?: PromptMetadata | null;
  recording_disclaimer_enabled: boolean;
  recording_disclaimer?: string | null;
}

export interface Page<T> {
  items: Array<T>;
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface PromptVersionMetadata {
  id: string;
  created_at?: number | null;
  created_by_user_id?: string | null;
  created_by_display_name?: string | null;
  source_action?: string | null;
  change_reason?: string | null;
}

export interface PromptVersionDetail extends PromptVersionMetadata {
  template_id: string;
  snapshot: Record<string, any>;
}

export interface PromptVersionDiff {
  left: PromptVersionMetadata;
  right: PromptVersionMetadata;
  left_text: string;
  right_text: string;
  summary: { added: number; removed: number };
}

export type CreateFolder = Pick<Folder, "name"> & {
  parent_id?: string | null;
};
export type PatchFolder = Partial<CreateFolder>;
export type CreatePromptTemplate = Omit<
  PromptTemplate,
  | "id"
  | "created_at"
  | "updated_at"
  | "updated_by_user_id"
  | "updated_by_display_name"
  | "business_unit_id"
>;
export type PatchPromptTemplate = Partial<CreatePromptTemplate>;
