import { memo, useEffect, useRef, useState } from "react";
import {
  Copy,
  Download,
  FileText,
  Loader2,
  Pencil,
  RefreshCw,
  RotateCcw,
  Save,
} from "lucide-react";
import { ViewerPager } from "./ViewerPager";
import { AnalysisTab } from "./AnalysisTab";
import { TranscriptionTab } from "./TranscriptionTab";
import type { TranscriptionSegment } from "@/lib/transcription-parser";
import { captureException, exposeFeature, featureEvent } from "@/lib/telemetry";
import {
  getAttemptFileName,
  getDisplayFilename,
  getFileType,
} from "@/components/lazy/documentViewerAttempts";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { MotionDiv } from "@/components/ui/motion";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { updateAnalysisDocument } from "@/features/recordings/data/api";
import { useAnalysisAttemptNavigation } from "@/hooks/useAnalysisAttemptNavigation";
import { AnimatePresence, fadeIn } from "@/lib/motion";


interface ContentTabsProps {
  multipleSources?: boolean;
  sources?: Array<{ id: string; source_id: string; file_name: string; status: string }>;
  selectedSourceId?: string;
  onSelectSource?: (id: string) => void;
  onDownloadSource?: () => void;
  transcriptionText: string | undefined;
  analysisText: string | undefined;
  analysisUpdateKey?: number;
  analysisFilePath: string | undefined;
  analysisAttempts?: Array<{
    attempt?: number;
    analysis_file_path: string;
    created_at?: string;
  }>;
  analysisInProgress?: boolean;
  jobId: string;
  createdAt: string;
  transcriptionFilePath: string | undefined;
  isTranscriptionProcessing: boolean;
  shouldShowTranscriptionError: boolean;
  transcriptionError: any;
  onRefetchTranscription: () => void;
  canEdit: boolean;
  onReprocess?: () => void;
  onAnalysisUpdated?: (analysisText: string) => void;
  onSegmentClick: (segment: TranscriptionSegment) => void;
  onDownload: (url: string, fileName: string) => void;
  compact: boolean;
  isMobile: boolean;
  isTinyScreen: boolean;
}

/**
 * Main content tabs container for transcription and analysis
 * Handles tab switching and refresh functionality
 */
export const ContentTabs = memo(function ContentTabsView({
  transcriptionText,
  multipleSources = false,
  sources = [],
  selectedSourceId,
  onSelectSource,
  onDownloadSource,
  analysisText,
  analysisUpdateKey,
  analysisFilePath,
  analysisAttempts,
  analysisInProgress,
  jobId,
  createdAt,
  transcriptionFilePath,
  isTranscriptionProcessing,
  shouldShowTranscriptionError,
  transcriptionError,
  onRefetchTranscription,
  canEdit,
  onReprocess,
  onAnalysisUpdated,
  onSegmentClick,
  onDownload,
  compact,
  isMobile,
  isTinyScreen,
}: ContentTabsProps) {
  const isRecent =
    Boolean(createdAt) &&
    new Date(createdAt).getTime() > Date.now() - 10 * 24 * 60 * 60 * 1000;
  const [activeTab, setActiveTab] = useState("transcription");
  const openedView = useRef<string | undefined>(undefined);
  const [isAnalysisEditing, setIsAnalysisEditing] = useState(false);
  const [isAnalysisSaving, setIsAnalysisSaving] = useState(false);
  const [analysisSaveRequestKey, setAnalysisSaveRequestKey] = useState(0);
  const {
    activeAnalysisFilePath,
    activeAttemptNumber,
    attemptIndex,
    normalizedAttempts,
    setAttemptIndex,
    shouldUseProvidedText,
    totalAttempts,
  } = useAnalysisAttemptNavigation({ analysisAttempts, analysisFilePath });
  const sourceIndex =
    sources.findIndex((file) => file.id === selectedSourceId) + 1;
  const source = sourceIndex > 0 ? sources[sourceIndex - 1] : undefined;
  const hasAnalysis = Boolean(
    (analysisText && analysisText.trim() !== "") ||
    analysisFilePath ||
    normalizedAttempts.length,
  );
  const showAnalysisControls = activeTab === "analysis" && hasAnalysis;
  const canEditActiveMarkdown =
    canEdit && showAnalysisControls && getFileType(activeAnalysisFilePath) === "md";
  const visibleText = activeTab === "analysis" ? (shouldUseProvidedText ? analysisText : undefined) : transcriptionText;

  useEffect(() => {
    const view = `${jobId}:${activeTab}`;
    const canOpen = activeTab === "analysis" ? hasAnalysis : Boolean(transcriptionText);
    if (!canOpen || openedView.current === view) return;
    openedView.current = view;
    if (activeTab === "analysis" && hasAnalysis) {
      exposeFeature("analysis_open", { job_id: jobId });
      if (visibleText) exposeFeature("analysis_copy", { job_id: jobId });
      exposeFeature("analysis_download", { job_id: jobId });
      featureEvent("analysis_open", "succeeded", { job_id: jobId });
    }
    if (activeTab === "transcription" && transcriptionText) {
      exposeFeature("transcript_open", { job_id: jobId });
      exposeFeature("transcript_copy", { job_id: jobId });
      exposeFeature("transcript_download", { job_id: jobId });
      if (canEdit) exposeFeature("speaker_edit", { job_id: jobId });
      featureEvent("transcript_open", "succeeded", { job_id: jobId });
    }
    if (canEditActiveMarkdown) exposeFeature("analysis_edit", { job_id: jobId });
  }, [activeTab, jobId, hasAnalysis, Boolean(transcriptionText), canEdit, canEditActiveMarkdown]);

  const copyVisibleContent = async () => {
    const text = visibleText;
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      featureEvent(activeTab === "analysis" ? "analysis_copy" : "transcript_copy", "succeeded", { job_id: jobId });
    } catch (error) {
      captureException(error, { job_id: jobId });
    }
  };

  const downloadActiveAnalysis = () => {
    if (!activeAnalysisFilePath) return;
    onDownload(
      activeAnalysisFilePath,
      getAttemptFileName(
        getDisplayFilename(activeAnalysisFilePath),
        activeAttemptNumber,
      ),
    );
  };

  const saveActiveAnalysis = async (
    updatedContent: string,
    analysisPath?: string,
  ) => {
    await updateAnalysisDocument(jobId, updatedContent, analysisPath);
    onAnalysisUpdated?.(updatedContent);
  };

  useEffect(() => {
    if (analysisUpdateKey) {
      setActiveTab("analysis");
    }
  }, [analysisUpdateKey]);

  useEffect(() => {
    setIsAnalysisEditing(false);
    setIsAnalysisSaving(false);
  }, [activeAnalysisFilePath]);

  return (
    <Card className="border-border/50 bg-card/50 w-full overflow-hidden backdrop-blur-sm">
      <Tabs value={activeTab} onValueChange={setActiveTab} className="w-full">
        <CardHeader className="xs:pb-3 pb-2 sm:pb-4">
          <div className="xs:gap-3 flex flex-col items-stretch gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-0">
            <TabsList className="xs:gap-2 grid w-full grid-cols-2 gap-1 sm:w-auto">
              <TabsTrigger
                value="transcription"
                className="xs:gap-1.5 xs:text-xs xs:px-2 flex items-center gap-1 px-1.5 text-[0.7rem] sm:gap-2 sm:px-3 sm:text-sm"
              >
                <FileText className="h-3 w-3 flex-shrink-0 sm:h-4 sm:w-4" />
                <span className="truncate">Transcription</span>
              </TabsTrigger>
              <TabsTrigger
                value="analysis"
                className="xs:gap-1.5 xs:text-xs xs:px-2 flex items-center gap-1 px-1.5 text-[0.7rem] sm:gap-2 sm:px-3 sm:text-sm"
              >
                <FileText className="h-3 w-3 flex-shrink-0 sm:h-4 sm:w-4" />
                <span className="truncate">Analysis</span>
              </TabsTrigger>
            </TabsList>
            <div className="flex w-full items-center justify-end gap-1 overflow-x-auto sm:ml-2 sm:w-auto sm:gap-2">
              {activeTab === "transcription" && multipleSources && sources.length > 0 && onSelectSource && (
                <ViewerPager item="source file" index={sourceIndex} count={sources.length + 1}
                  label={source ? `[${source.source_id}] ${source.file_name}` : "All sources"}
                  onChange={(index) => onSelectSource(sources[index - 1]?.id ?? "")} />
              )}
              {visibleText && <Button size="sm" variant="outline" onClick={() => void copyVisibleContent()} aria-label="Copy visible content"><Copy className="h-4 w-4" /></Button>}
              {showAnalysisControls ? (
                <>
                  {onReprocess && (
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={onReprocess}
                      disabled={analysisInProgress}
                      aria-label="Reprocess Analysis"
                      className="h-8 w-8 flex-shrink-0 px-0 sm:w-auto sm:px-3"
                    >
                      <RotateCcw
                        className={
                          analysisInProgress
                            ? "h-3.5 w-3.5 animate-spin sm:h-4 sm:w-4"
                            : "h-3.5 w-3.5 sm:h-4 sm:w-4"
                        }
                      />
                      <span className="ml-2 hidden sm:inline">Reprocess</span>
                    </Button>
                  )}
                  {canEditActiveMarkdown && (
                    <Button
                      variant={isAnalysisEditing ? "default" : "secondary"}
                      size="sm"
                      onClick={() => {
                        if (isAnalysisEditing) {
                          setAnalysisSaveRequestKey((key) => key + 1);
                          return;
                        }
                        featureEvent("analysis_edit", "attempted", { job_id: jobId });
                        setIsAnalysisEditing(true);
                      }}
                      disabled={isAnalysisSaving}
                      aria-label={
                        isAnalysisEditing
                          ? "Save Analysis"
                          : "Edit Analysis"
                      }
                      className="h-8 w-8 flex-shrink-0 px-0 sm:w-auto sm:px-3"
                    >
                      {isAnalysisSaving ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin sm:h-4 sm:w-4" />
                      ) : isAnalysisEditing ? (
                        <Save className="h-3.5 w-3.5 sm:h-4 sm:w-4" />
                      ) : (
                        <Pencil className="h-3.5 w-3.5 sm:h-4 sm:w-4" />
                      )}
                      <span className="ml-2 hidden sm:inline">
                        {isAnalysisEditing ? "Save" : "Edit"}
                      </span>
                    </Button>
                  )}
                  {normalizedAttempts.length > 1 && (
                    <ViewerPager item="analysis attempt" index={attemptIndex} count={normalizedAttempts.length}
                      label={`${activeAttemptNumber}/${totalAttempts}`} onChange={setAttemptIndex} />
                  )}
                  {activeAnalysisFilePath && (
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={downloadActiveAnalysis}
                      aria-label="Download Analysis"
                      className="h-8 w-8 flex-shrink-0 px-0 sm:w-auto sm:px-3"
                    >
                      <Download className="h-3.5 w-3.5 sm:h-4 sm:w-4" />
                      <span className="ml-2 hidden sm:inline">Download</span>
                    </Button>
                  )}
                </>
              ) : transcriptionText ? (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={onRefetchTranscription}
                  disabled={isTranscriptionProcessing}
                  className="h-8 w-8 flex-shrink-0 px-0 sm:w-auto sm:px-3"
                >
                  {isTranscriptionProcessing ? (
                    <Loader2 className="h-3.5 w-3.5 flex-shrink-0 animate-spin sm:h-4 sm:w-4" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5 flex-shrink-0 sm:h-4 sm:w-4" />
                  )}
                  <span className="ml-2 hidden sm:inline">Refresh</span>
                </Button>
              ) : null}
            </div>
          </div>
        </CardHeader>
        <CardContent className="xs:px-4 px-2 sm:px-6">
          <AnimatePresence mode="wait">
            {activeTab === "transcription" && (
              <TabsContent
                value="transcription"
                className="xs:space-y-4 mt-0 space-y-3"
                forceMount
              >
                <MotionDiv
                  key="transcription-tab"
                  variants={fadeIn}
                  initial="hidden"
                  animate="visible"
                  exit="exit"
                >
                  {source && source.status !== "processed" ? (
                    <p role="status" className="text-muted-foreground py-4 text-sm">
                      {source.status.endsWith("failed") ? "Transcript unavailable for this file." : "Waiting for this file’s transcript."}
                    </p>
                  ) : <TranscriptionTab
                    jobId={jobId}
                    transcriptionText={transcriptionText}
                    isProcessing={isTranscriptionProcessing}
                    shouldShowError={shouldShowTranscriptionError}
                    error={transcriptionError}
                    isRecent={isRecent}
                    transcriptionFilePath={selectedSourceId ? undefined : transcriptionFilePath}
                    onDownloadSource={selectedSourceId ? onDownloadSource : undefined}
                    onRefetch={onRefetchTranscription}
                    canEdit={canEdit && !multipleSources}
                    onReprocess={onReprocess}
                    onSegmentClick={multipleSources ? undefined : onSegmentClick}
                    onDownload={onDownload}
                    compact={compact}
                    isMobile={isMobile}
                    isTinyScreen={isTinyScreen}
                  />}
                </MotionDiv>
              </TabsContent>
            )}
            {activeTab === "analysis" && (
              <TabsContent
                value="analysis"
                className="xs:space-y-4 mt-0 space-y-3"
                forceMount
              >
                <MotionDiv
                  key="analysis-tab"
                  variants={fadeIn}
                  initial="hidden"
                  animate="visible"
                  exit="exit"
                >
                  <AnalysisTab
                    sourceNavigation={onSelectSource && sources.length ? {files: sources, open: (id) => {
                      onSelectSource(id);
                      setActiveTab("transcription");
                    }} : undefined}
                    analysisText={analysisText}
                    analysisUpdateKey={analysisUpdateKey}
                    analysisFilePath={analysisFilePath}
                    activeAnalysisFilePath={activeAnalysisFilePath}
                    shouldUseProvidedText={shouldUseProvidedText}
                    analysisAttempts={analysisAttempts}
                    jobId={jobId}
                    isEditing={isAnalysisEditing}
                    saveRequestKey={analysisSaveRequestKey}
                    onEditingChange={setIsAnalysisEditing}
                    onSavingChange={setIsAnalysisSaving}
                    onSave={saveActiveAnalysis}
                    compact={compact}
                  />
                </MotionDiv>
              </TabsContent>
            )}
          </AnimatePresence>
        </CardContent>
      </Tabs>
    </Card>
  );
});
