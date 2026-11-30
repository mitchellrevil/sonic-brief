import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { PromptTemplate } from "@/shared/data/templates";
import { PreSessionForm } from "@/features/uploads/media/PreSessionForm";
import {
  parseTranscriptionVocabulary,
  sessionVocabularyError,
} from "@/lib/transcription-vocabulary";

afterEach(cleanup);

it("combines comma and line-separated input without blanks or case duplicates", () => {
  expect(parseTranscriptionVocabulary(" EHCP, ehcp\n Athersley,,\n")).toEqual([
    "EHCP",
    "Athersley",
  ]);
  expect(() =>
    parseTranscriptionVocabulary(
      Array.from({ length: 101 }, (_, i) => `word${i}`).join(","),
    ),
  ).toThrow("100 names");
});

it("does not add a standalone hints box to session details", () => {
  const onChange = vi.fn();
  render(
    <PreSessionForm
      categories={[]}
      subcategories={[{ id: "template", name: "Meeting" } as PromptTemplate]}
      currentCategory="folder"
      currentSubcategory="template"
      preSessionSections={[]}
      preSessionFormData={{}}
      hasFormFields={false}
      viewMode="preview"
      setViewMode={vi.fn()}
      handlePreSessionInputChange={onChange}
      promptPreviewText=""
      promptPreviewOpen={false}
      setPromptPreviewOpen={vi.fn()}
      copiedPrompt={false}
      handleCopyPrompt={vi.fn()}
    />,
  );
  expect(
    screen.queryByRole("textbox", { name: /Names and specialist terms/ }),
  ).toBeNull();
});

it("validates only marked text answers and combines their limits", () => {
  const sections = [
    {
      fields: [
        {
          name: "names",
          label: "Names",
          type: "text" as const,
          transcription_hint: true,
        },
        {
          name: "terms",
          label: "Terms",
          type: "textarea" as const,
          transcription_hint: true,
        },
        { name: "notes", label: "Notes", type: "text" as const },
      ],
    },
  ];
  expect(
    sessionVocabularyError(sections, { names: "EHCP", notes: "x".repeat(101) }),
  ).toBeUndefined();
  expect(
    sessionVocabularyError(sections, { names: "x".repeat(101) }),
  ).toContain("100 characters");
  expect(
    sessionVocabularyError(sections, {
      names: Array.from({ length: 60 }, (_, i) => `name${i}`).join(","),
      terms: Array.from({ length: 41 }, (_, i) => `term${i}`).join("\n"),
    }),
  ).toContain("100 names");
});
