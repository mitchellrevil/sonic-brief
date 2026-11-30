import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import type { MediaUploadValues } from "@/shared/schema/audio-upload.schema";
import type { UseFormReturn } from "react-hook-form";
import { getMissingRequiredFieldsFromSections } from "@/components/shared/FormValidator";
import { sessionVocabularyError } from "@/lib/transcription-vocabulary";
import { useTemplates } from "@/shared/data/templates";

/** Own template selection, its session fields and preview for either upload path. */
export function useUploadTemplate({
  form,
  currentCategory,
  currentSubcategory,
  isMobile,
}: {
  form: UseFormReturn<MediaUploadValues>;
  currentCategory?: string;
  currentSubcategory?: string;
  isMobile: boolean;
}) {
  // Category state
  const [expandedCategories, setExpandedCategories] = useState<Set<string>>(
    new Set(),
  );
  const [categorySearch, setCategorySearch] = useState("");

  // Pre-session form state
  const [preSessionFormData, setPreSessionFormData] = useState<
    Record<string, any>
  >({});
  const [viewMode, setViewMode] = useState<"form" | "preview">("preview");

  const [promptPreviewOpen, setPromptPreviewOpen] = useState(true);
  const [copiedPrompt, setCopiedPrompt] = useState(false);
  const [showSelector, setShowSelector] = useState(false);
  // Use category data hook
  const {
    folders: categories,
    templates: subcategories,
    isLoading: isLoadingCategories,
    getTemplatesForFolder: getSubcategoriesForCategory,
  } = useTemplates("runtime");

  // Pre-session sections derived from current subcategory
  const currentSubcategoryData = useMemo(
    () =>
      subcategories.find(
        (subcategory) => subcategory.id === currentSubcategory,
      ),
    [subcategories, currentSubcategory],
  );

  const preSessionSections = useMemo(
    () => currentSubcategoryData?.pre_session_talking_points ?? [],
    [currentSubcategoryData],
  );

  const hasFormFields = useMemo(
    () => preSessionSections.some((section: any) => section.fields.length > 0),
    [preSessionSections],
  );

  // Prompt preview text
  const promptPreviewText = useMemo(() => {
    if (!currentSubcategory) return "";
    const sub = subcategories.find((s) => s.id === currentSubcategory);
    if (!sub?.prompts)
      return "No template content found for this meeting type.";
    return Object.entries(sub.prompts)
      .map(([k, v]) => `${k}:\n${v}`)
      .join("\n\n---\n\n");
  }, [currentSubcategory, subcategories]);

  // Update view mode based on form fields
  useEffect(() => {
    if (hasFormFields) {
      setViewMode("form");
    } else {
      setViewMode("preview");
    }
    setPreSessionFormData({});
  }, [hasFormFields, currentSubcategory]);

  // Validate pre-session form
  const validatePreSessionForm = useCallback(() => {
    const error = sessionVocabularyError(preSessionSections, preSessionFormData);
    if (error) {
      toast.error(error);
      return false;
    }
    if (!hasFormFields) return true;
    const missing = getMissingRequiredFieldsFromSections(
      preSessionSections,
      preSessionFormData,
    );

    if (missing.length > 0) {
      toast.error(`Please fill in required fields: ${missing.join(", ")}`);
      return false;
    }
    return true;
  }, [hasFormFields, preSessionSections, preSessionFormData]);

  // Toggle category expansion
  const toggleCategory = useCallback((categoryId: string) => {
    setExpandedCategories((prev) => {
      const newSet = new Set(prev);
      if (newSet.has(categoryId)) {
        newSet.delete(categoryId);
      } else {
        newSet.add(categoryId);
      }
      return newSet;
    });
  }, []);

  // Handle category selection
  const handleCategorySelect = useCallback(
    (id: string) => {
      form.setValue("promptCategory", id);
      form.setValue("promptSubcategory", "");
      form.clearErrors("promptCategory");
      form.clearErrors("promptSubcategory");
      form.trigger(["promptCategory", "promptSubcategory"]);

      if (!expandedCategories.has(id)) {
        toggleCategory(id);
      }
    },
    [form, expandedCategories, toggleCategory],
  );

  // Handle subcategory selection
  const handleSubcategorySelect = useCallback(
    (id: string) => {
      const subcategory = subcategories.find((s) => s.id === id);
      if (!subcategory) return;

      const parentCategoryId = subcategory.folder_id;
      if (!currentCategory || currentCategory !== parentCategoryId) {
        form.setValue("promptCategory", parentCategoryId);
        form.clearErrors("promptCategory");
        if (!expandedCategories.has(parentCategoryId)) {
          toggleCategory(parentCategoryId);
        }
      }

      form.setValue("promptSubcategory", id);
      form.clearErrors("promptSubcategory");
      form.trigger(["promptCategory", "promptSubcategory"]);

      if (isMobile) {
        setShowSelector(false);
      }
    },
    [
      subcategories,
      currentCategory,
      form,
      expandedCategories,
      toggleCategory,
      isMobile,
    ],
  );

  // Handle pre-session input change
  const handlePreSessionInputChange = useCallback(
    (fieldName: string, value: unknown) => {
      setPreSessionFormData((prev) => ({
        ...prev,
        [fieldName]: value,
      }));
    },
    [],
  );

  // Handle copy prompt
  const handleCopyPrompt = useCallback(() => {
    if (!promptPreviewText) return;
    navigator.clipboard.writeText(promptPreviewText).then(() => {
      setCopiedPrompt(true);
      setTimeout(() => setCopiedPrompt(false), 1500);
    });
  }, [promptPreviewText]);

  const resetTemplate = useCallback(() => {
    setPreSessionFormData({});
    setExpandedCategories(new Set());
  }, []);

  return {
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
  };
}
