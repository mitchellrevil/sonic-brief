import { useCallback, useEffect, useRef, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { useAttachmentUpload } from "../../attachments/useAttachmentUpload";
import { getFileType, sanitizeFilename } from "../mediaFiles";
import { useUploadTemplate } from "./useUploadTemplate";
import type { AudioFfmpegMetadata } from "@/lib/ffmpegConvert";
import type { useTemplates } from "@/shared/data/templates";
import type { MediaUploadValues } from "@/shared/schema/audio-upload.schema";
import type {
  AudioUploadMetadata,
  RecordingSettings,
} from "@/types/audio-upload";
import type { FileTypeKey } from "../mediaFiles";
import {
  isUploadCancelledError,
  uploadFile,
  useRefreshRecordings,
} from "@/features/recordings";
import { useIsMobile } from "@/hooks/useMobile";
import { validateAndGetAudioMetadata } from "@/lib/file-utils";
import { isOnlineSync } from "@/lib/online-status";
import { mediaUploadSchema } from "@/shared/schema/audio-upload.schema";


export { getFileType, sanitizeFilename, FILE_TYPES } from "../mediaFiles";
export type { FileTypeKey } from "../mediaFiles";

type UploadPhase = "idle" | "uploading" | "finalizing";

export interface UseMediaUploadResult {
  validatePreSessionForm: () => boolean;
  // Form instance
  form: ReturnType<typeof useForm<MediaUploadValues>>;
  formValues: MediaUploadValues;

  // File state
  selectedFiles: Array<File>;
  batchUpload: ReturnType<typeof useAttachmentUpload>;
  handleFilesSelect: (files: Array<File>, replace?: boolean) => void;
  removeSelectedFile: (index: number) => void;
  fileType: FileTypeKey | null;
  fileInputRef: React.RefObject<HTMLInputElement | null>;

  // Category state
  currentCategory: string | undefined;
  currentSubcategory: string | undefined;
  expandedCategories: Set<string>;
  categorySearch: string;
  setCategorySearch: (search: string) => void;

  // Runtime-scoped catalog data shared with recording uploads.
  categories: ReturnType<typeof useTemplates>["folders"];
  subcategories: ReturnType<typeof useTemplates>["templates"];
  getSubcategoriesForCategory: ReturnType<
    typeof useTemplates
  >["getTemplatesForFolder"];
  isLoadingCategories: boolean;

  // Pre-session form state
  preSessionFormData: Record<string, any>;
  preSessionSections: Array<any>;
  hasFormFields: boolean;
  viewMode: "form" | "preview";
  setViewMode: (mode: "form" | "preview") => void;

  // Transcript state
  transcriptText: string;
  setTranscriptText: (text: string) => void;
  showTranscriptInput: boolean;
  setShowTranscriptInput: (show: boolean) => void;

  // Upload/conversion state
  isConverting: boolean;
  conversionProgress: number;
  conversionStep: string;
  isSubmitting: boolean;
  isUploading: boolean;
  isFinalizing: boolean;
  isUploadCancelled: boolean;
  isUploadCancellable: boolean;
  uploadProgress: { loaded: number; total: number; percentage: number } | null;
  uploadSuccessJobId: string | null;
  uploadError: string | null;
  activeUploadFileName: string | null;

  // UI state
  promptPreviewOpen: boolean;
  setPromptPreviewOpen: (open: boolean) => void;
  copiedPrompt: boolean;
  promptPreviewText: string;
  showSelector: boolean;
  setShowSelector: (show: boolean) => void;
  isWindowDrag: boolean;
  setIsWindowDrag: (drag: boolean) => void;
  isMobile: boolean;

  // Callbacks
  handleFileSelect: (file: File) => void;
  handleDrop: (e: React.DragEvent) => void;
  handleTranscriptUpload: () => void;
  handleCategorySelect: (id: string) => void;
  handleSubcategorySelect: (id: string) => void;
  handlePreSessionInputChange: (fieldName: string, value: unknown) => void;
  handleCopyPrompt: () => void;
  toggleCategory: (categoryId: string) => void;
  onSubmit: (values: MediaUploadValues) => Promise<void>;
  resetForm: (options?: { clearSuccess?: boolean }) => void;
  finishBatchUpload: (jobId: string) => void;
  dismissUploadError: () => void;
  cancelUpload: () => void;
}

interface UseMediaUploadOptions {
  teamsEventId?: string;
  initialMediaFile?: File | null;
  onSuccess?: (jobId: string) => void;
}

export function useMediaUpload(
  options?: UseMediaUploadOptions,
): UseMediaUploadResult {
  const { initialMediaFile, onSuccess, teamsEventId } = options ?? {};
  const isMobile = useIsMobile();
  const refreshRecordings = useRefreshRecordings();
  const batchUpload = useAttachmentUpload();
  const [selectedFiles, setSelectedFiles] = useState<Array<File>>([]);

  // Refs
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const ffmpegMetadataRef = useRef<AudioFfmpegMetadata>({});
  const abortControllerRef = useRef<AbortController | null>(null);
  const activeUploadIdRef = useRef(0);
  const uploadPhaseRef = useRef<UploadPhase>("idle");

  // Form state
  const form = useForm<MediaUploadValues>({
    resolver: zodResolver(mediaUploadSchema),
  });
  const formValues = form.watch();
  const currentCategory = formValues.promptCategory;
  const currentSubcategory = formValues.promptSubcategory;

  const {
    expandedCategories,
    categorySearch,
    setCategorySearch,
    categories,
    subcategories,
    getSubcategoriesForCategory,
    isLoadingCategories,
    preSessionFormData,
    preSessionSections,
    hasFormFields,
    viewMode,
    setViewMode,
    promptPreviewOpen,
    setPromptPreviewOpen,
    copiedPrompt,
    promptPreviewText,
    showSelector,
    setShowSelector,
    validatePreSessionForm,
    handleCategorySelect,
    handleSubcategorySelect,
    handlePreSessionInputChange,
    handleCopyPrompt,
    toggleCategory,
    resetTemplate,
  } = useUploadTemplate({
    form,
    currentCategory,
    currentSubcategory,
    isMobile,
  });

  // File type state
  const [fileType, setFileType] = useState<FileTypeKey | null>(null);

  // Transcript state
  const [transcriptText, setTranscriptText] = useState("");
  const [showTranscriptInput, setShowTranscriptInput] = useState(false);

  // Conversion state
  const [isConverting, setIsConverting] = useState(false);
  const [conversionProgress, setConversionProgress] = useState(0);
  const [conversionStep, setConversionStep] = useState("");

  // Upload state
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<{
    loaded: number;
    total: number;
    percentage: number;
  } | null>(null);
  const [uploadSuccessJobId, setUploadSuccessJobId] = useState<string | null>(
    null,
  );
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [activeUploadFileName, setActiveUploadFileName] = useState<
    string | null
  >(null);
  const [isFinalizing, setIsFinalizing] = useState(false);
  const [isUploadCancelled, setIsUploadCancelled] = useState(false);

  // UI state
  const [isWindowDrag, setIsWindowDrag] = useState(false);

  // Set initial media file if provided
  useEffect(() => {
    if (initialMediaFile) {
      form.setValue("mediaFile", initialMediaFile);
      setFileType(getFileType(initialMediaFile));
      setSelectedFiles([initialMediaFile]);
    }
  }, [initialMediaFile, form]);

  const reportSuccessfulUpload = useCallback((jobId: string) => {
    setUploadSuccessJobId(jobId);
    toast.success(`File processed successfully! Job ID: ${jobId}`);
    onSuccess?.(jobId);
  }, [onSuccess]);

  // Upload mutation
  const { mutateAsync: uploadMediaMutation, isPending: isUploading } =
    useMutation({
      mutationKey: ["sonic-brief/upload-media"],
      networkMode: "always",
      mutationFn: async (
        values: MediaUploadValues & {
          uploadMetadata?: AudioUploadMetadata;
          signal: AbortSignal;
          uploadId: number;
        },
      ) =>
        await uploadFile(
          values.mediaFile,
          values.promptCategory,
          values.promptSubcategory,
          preSessionFormData,
          (progress: { loaded: number; total: number; percentage: number }) =>
            setUploadProgress(progress),
          values.uploadMetadata,
          values.signal,
          (phase) => {
            if (
              values.uploadId === activeUploadIdRef.current &&
              !values.signal.aborted
            ) {
              uploadPhaseRef.current = phase;
              setIsFinalizing(phase === "finalizing");
            }
          },
        ),
      onSuccess: (data, values) => {
        if (
          values.signal.aborted ||
          values.uploadId !== activeUploadIdRef.current
        ) {
          return;
        }
        setUploadProgress(null);
        setUploadError(null);
        refreshRecordings();

        if (data.queued) {
          setUploadSuccessJobId(null);
          toast.success("Recording queued for upload", {
            description: "Will upload automatically when you're back online",
          });
        } else {
          reportSuccessfulUpload(data.job_id ?? "Unknown");
        }
      },
      onError: (error, values) => {
        if (values.uploadId !== activeUploadIdRef.current) {
          return;
        }
        uploadPhaseRef.current = "idle";
        if (isUploadCancelledError(error, values.signal)) {
          setUploadProgress(null);
          setUploadError(null);
          setUploadSuccessJobId(null);
          setIsUploadCancelled(true);
          return;
        }
        const message =
          error instanceof Error
            ? error.message
            : `There was an error processing your file. Please try again.`;
        setUploadError(message);
        toast.error(message);
        setUploadProgress(null);
      },
    });

  useEffect(
    () => () => {
      if (uploadPhaseRef.current !== "finalizing") {
        abortControllerRef.current?.abort();
      }
    },
    [],
  );
  // Prevent page refresh during upload
  useEffect(() => {
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      if (isUploading || isConverting || isSubmitting) {
        event.preventDefault();
        event.returnValue =
          "Upload in progress. Are you sure you want to leave?";
      }
    };

    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [isUploading, isConverting, isSubmitting]);

  // Convert file to WAV
  const convertToWav = useCallback(async (file: File): Promise<File> => {
    const { convertToWavWithFFmpeg } = await import("@/lib/ffmpegConvert");
    return await convertToWavWithFFmpeg(file, {
      setIsConverting,
      setConversionProgress,
      setConversionStep,
      onMetadata: (meta) => {
        ffmpegMetadataRef.current = meta;
      },
    });
  }, []);

  // Handle file selection
  const handleFileSelect = useCallback(
    (file: File) => {
      if (batchUpload.busy || batchUpload.jobId) return;
      setSelectedFiles([file]);
      setUploadSuccessJobId(null);
      setUploadError(null);
      setIsUploadCancelled(false);
      setActiveUploadFileName(file.name);
      form.setValue("mediaFile", file);
      setFileType(getFileType(file));
      setTranscriptText("");
      setShowTranscriptInput(false);
      form.clearErrors("mediaFile");
    },
    [form, batchUpload.busy, batchUpload.jobId],
  );

  const handleFilesSelect = useCallback(
    (files: Array<File>, replace = false) => {
      if (!files.length || batchUpload.busy || batchUpload.jobId) return;
      const next = teamsEventId ? [files[0]] : [...(replace ? [] : selectedFiles), ...files];
      if (next.length > 10) {
        form.setError("mediaFile", { type: "manual", message: "Choose no more than 10 files." });
        return;
      }
      handleFileSelect(next[0]);
      setSelectedFiles(next);
    },
    [handleFileSelect, selectedFiles, teamsEventId, form, batchUpload.busy, batchUpload.jobId],
  );

  const removeSelectedFile = useCallback(
    (index: number) => {
      if (batchUpload.busy || batchUpload.jobId) return;
      const remaining = selectedFiles.filter(
        (_, position) => position !== index,
      );
      setSelectedFiles(remaining);
      form.clearErrors("mediaFile");
      form.setValue("mediaFile", remaining[0]);
      setFileType(remaining[0] ? getFileType(remaining[0]) : null);
    },
    [selectedFiles, form, batchUpload.busy, batchUpload.jobId],
  );

  // Handle drag drop
  const handleDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      setIsWindowDrag(false);
      const files = Array.from(e.dataTransfer.files);
      if (files.length > 0) handleFilesSelect(files);
    },
    [handleFilesSelect],
  );

  // Handle transcript upload
  const handleTranscriptUpload = useCallback(() => {
    if (!transcriptText.trim()) {
      toast.error("Please enter transcript text");
      return;
    }

    const timestamp = new Date().toISOString().replace(/[:.]/g, "-");
    const fileName = `transcript-${timestamp}.txt`;
    const transcriptFile = new (window as any).File(
      [transcriptText],
      fileName,
      {
        type: "text/plain",
        lastModified: Date.now(),
      },
    ) as File;

    setSelectedFiles([transcriptFile]);
    form.setValue("mediaFile", transcriptFile);
    setUploadSuccessJobId(null);
    form.trigger("mediaFile");
    setFileType("transcript");
    setShowTranscriptInput(false);
    setUploadError(null);
    setIsUploadCancelled(false);
    setActiveUploadFileName(fileName);
    form.clearErrors("mediaFile");
    toast.success("Transcript uploaded successfully!");
  }, [transcriptText, form]);

  // Reset form
  const resetForm = useCallback(
    (resetOptions?: { clearSuccess?: boolean }) => {
      if (uploadPhaseRef.current === "finalizing" || batchUpload.busy) {
        return;
      }

      abortControllerRef.current?.abort();
      abortControllerRef.current = null;
      activeUploadIdRef.current += 1;
      uploadPhaseRef.current = "idle";
      const shouldClearSuccess = resetOptions?.clearSuccess ?? true;

      batchUpload.reset();
      setSelectedFiles([]);
      form.reset({
        mediaFile: undefined,
        promptCategory: "",
        promptSubcategory: "",
      });
      resetTemplate();
      setFileType(null);
      setTranscriptText("");
      setShowTranscriptInput(false);
      setUploadProgress(null);
      setUploadError(null);
      setIsUploadCancelled(false);
      setIsFinalizing(false);
      if (shouldClearSuccess) {
        setUploadSuccessJobId(null);
        setActiveUploadFileName(null);
      }
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
      form.clearErrors();
    },
    [form, batchUpload.reset, batchUpload.busy, resetTemplate],
  );

  const finishBatchUpload = useCallback((jobId: string) => {
    resetForm({ clearSuccess: false });
    reportSuccessfulUpload(jobId);
  }, [resetForm, reportSuccessfulUpload]);

  const dismissUploadError = useCallback(() => {
    setUploadError(null);
    setIsUploadCancelled(false);
  }, []);

  const cancelUpload = useCallback(() => {
    const controller = abortControllerRef.current;
    if (
      !controller ||
      controller.signal.aborted ||
      uploadPhaseRef.current === "finalizing"
    ) {
      return;
    }

    controller.abort();
    setUploadProgress(null);
    setUploadError(null);
    setUploadSuccessJobId(null);
    setIsUploadCancelled(true);
  }, []);

  // Submit handler
  const onSubmit = useCallback(
    async (values: MediaUploadValues) => {
      setIsSubmitting(true);
      setUploadError(null);
      setIsUploadCancelled(false);

      if (!values.mediaFile) {
        toast.error("Please select or upload a media file before submitting.");
        form.setError("mediaFile", {
          type: "manual",
          message: "Please add a media file.",
        });
        setIsSubmitting(false);
        return;
      }

      if (!values.promptCategory) {
        toast.error("Please select a service area before submitting.");
        form.setError("promptCategory", {
          type: "manual",
          message: "Please select a service area.",
        });
        setIsSubmitting(false);
        return;
      }

      if (!values.promptSubcategory) {
        toast.error("Please select a meeting type before submitting.");
        form.setError("promptSubcategory", {
          type: "manual",
          message: "Please select a meeting type.",
        });
        setIsSubmitting(false);
        return;
      }

      if (!validatePreSessionForm()) {
        setIsSubmitting(false);
        return;
      }

      if (selectedFiles.length > 1 && !teamsEventId) {
        if (selectedFiles.length > 10) {
          form.setError("mediaFile", {
            type: "manual",
            message: "Choose no more than 10 files.",
          });
          setIsSubmitting(false);
          return;
        }
        const jobId = await batchUpload.upload(selectedFiles, {
          prompt_category_id: values.promptCategory,
          prompt_subcategory_id: values.promptSubcategory,
          pre_session_form_data: preSessionFormData,
        });
        setIsSubmitting(false);
        if (jobId) finishBatchUpload(jobId);
        return;
      }

      let processedFile = values.mediaFile;
      const originalFile = processedFile;
      const selectedFileType = getFileType(originalFile);
      let uploadMetadata: AudioUploadMetadata | undefined;
      ffmpegMetadataRef.current = {};

      if (processedFile) {
        const originalName = processedFile.name;
        const cleanName = sanitizeFilename(originalName);
        if (cleanName !== originalName) {
          processedFile = new (window as any).File([processedFile], cleanName, {
            type: processedFile.type,
            lastModified: processedFile.lastModified,
          }) as File;
        }
      }

      const isCurrentlyOnline = isOnlineSync();

      if (
        processedFile &&
        (selectedFileType === "audio" || selectedFileType === "video") &&
        isCurrentlyOnline
      ) {
        try {
          setIsConverting(true);
          setConversionProgress(0);
          setConversionStep("Starting conversion...");

          processedFile = await convertToWav(processedFile);

          if (ffmpegMetadataRef.current.convertedToWav === true) {
            toast.success("Media converted to WAV format successfully!");
          }
        } catch {
          toast.error(
            "Media conversion failed. Uploading original file instead.",
          );
          processedFile = values.mediaFile;
        } finally {
          setIsConverting(false);
          setConversionProgress(0);
          setConversionStep("");
        }
      } else {
        if (processedFile && !isCurrentlyOnline) {
          toast.info(
            "Offline: Uploading in original format, will process when online",
          );
        }
      }

      if (
        processedFile &&
        (selectedFileType === "audio" || selectedFileType === "video")
      ) {
        const wasConverted = ffmpegMetadataRef.current.convertedToWav === true;
        const convertedDurationSeconds =
          ffmpegMetadataRef.current.durationSeconds;
        const meta = await validateAndGetAudioMetadata(processedFile);
        const detectedDurationSeconds =
          meta.isValid && typeof meta.duration === "number"
            ? meta.duration
            : undefined;
        const durationSeconds =
          typeof convertedDurationSeconds === "number"
            ? convertedDurationSeconds
            : detectedDurationSeconds;

        const settings: RecordingSettings = {
          source_mime_type: values.mediaFile?.type,
          mime_type: processedFile.type || values.mediaFile?.type,
        };

        if (wasConverted && processedFile.type === "audio/wav") {
          settings.sample_rate_hz = 16000;
          settings.channels = 1;
          settings.codec = "pcm_s16le";
        }

        uploadMetadata = {
          audio_duration_seconds: durationSeconds,
          audio_duration_minutes:
            typeof durationSeconds === "number"
              ? durationSeconds / 60
              : undefined,
          recording_settings: settings,
        };
      }

      let controller: AbortController | null = null;
      let uploadId: number | null = null;

      try {
        setActiveUploadFileName(processedFile.name);
        controller = new AbortController();
        uploadId = activeUploadIdRef.current + 1;
        activeUploadIdRef.current = uploadId;
        abortControllerRef.current = controller;
        uploadPhaseRef.current = "uploading";
        setIsFinalizing(false);
        await uploadMediaMutation({
          ...values,
          mediaFile: processedFile,
          uploadMetadata: { ...uploadMetadata, teams_event_id: teamsEventId },
          signal: controller.signal,
          uploadId,
        });

        if (
          !controller.signal.aborted &&
          uploadId === activeUploadIdRef.current
        ) {
          uploadPhaseRef.current = "idle";
          setIsFinalizing(false);
          setIsSubmitting(false);
          resetForm({ clearSuccess: false });
        }
      } catch {
        // Error handled by mutation's onError callback
      } finally {
        if (controller && abortControllerRef.current === controller) {
          abortControllerRef.current = null;
        }
        if (uploadId === activeUploadIdRef.current) {
          uploadPhaseRef.current = "idle";
          setIsFinalizing(false);
          setIsSubmitting(false);
        }
      }
    },
    [
      form,
      uploadMediaMutation,
      selectedFiles,
      batchUpload.upload,
      finishBatchUpload,
      preSessionFormData,
      teamsEventId,
      validatePreSessionForm,
      convertToWav,
      resetForm,
    ],
  );

  return {
    selectedFiles,
    batchUpload,
    handleFilesSelect,
    removeSelectedFile,
    validatePreSessionForm,
    // Form
    form,
    formValues,

    // File state
    fileType,
    fileInputRef,

    // Category state
    currentCategory,
    currentSubcategory,
    expandedCategories,
    categorySearch,
    setCategorySearch,

    // Category data
    categories,
    subcategories,
    getSubcategoriesForCategory,
    isLoadingCategories,

    // Pre-session form state
    preSessionFormData,
    preSessionSections,
    hasFormFields,
    viewMode,
    setViewMode,

    // Transcript state
    transcriptText,
    setTranscriptText,
    showTranscriptInput,
    setShowTranscriptInput,

    // Upload/conversion state
    isConverting,
    conversionProgress,
    conversionStep,
    isSubmitting,
    isUploading,
    isFinalizing,
    isUploadCancelled,
    isUploadCancellable: isUploading && !isFinalizing && !isUploadCancelled,
    uploadProgress,
    uploadSuccessJobId,
    uploadError,
    activeUploadFileName,

    // UI state
    promptPreviewOpen,
    setPromptPreviewOpen,
    copiedPrompt,
    promptPreviewText,
    showSelector,
    setShowSelector,
    isWindowDrag,
    setIsWindowDrag,
    isMobile,

    // Callbacks
    handleFileSelect,
    handleDrop,
    handleTranscriptUpload,
    handleCategorySelect,
    handleSubcategorySelect,
    handlePreSessionInputChange,
    handleCopyPrompt,
    toggleCategory,
    onSubmit,
    resetForm,
    finishBatchUpload,
    dismissUploadError,
    cancelUpload,
  };
}
