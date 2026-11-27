import type { FormSection, FormsRecord } from "@/types/forms";
import { getFormFieldName } from "@/shared/schema/form-definition.schema";

export function sessionVocabularyError(
  sections: Array<FormSection>,
  answers: FormsRecord,
): string | undefined {
  const values = sections
    .flatMap((section) => section.fields)
    .flatMap((field) => {
      const value = answers[getFormFieldName(field)];
      return field.transcription_hint === true &&
        (field.type === "text" || field.type === "textarea") &&
        typeof value === "string"
        ? [value]
        : [];
    });
  return vocabularyError(values.join("\n"));
}

export function parseTranscriptionVocabulary(text: string): Array<string> {
  const phrases: Array<string> = [];
  const seen = new Set<string>();
  for (const value of text.split(/[,\n]/)) {
    const phrase = value.trim();
    const key = phrase.toLowerCase();
    if (!phrase || seen.has(key)) continue;
    if (phrase.length > 100) {
      throw new Error("Each name or term must be 100 characters or fewer.");
    }
    seen.add(key);
    phrases.push(phrase);
  }
  if (phrases.length > 100) throw new Error("Use at most 100 names or terms.");
  return phrases;
}

export function vocabularyError(text: unknown): string | undefined {
  try {
    parseTranscriptionVocabulary(typeof text === "string" ? text : "");
  } catch (error) {
    return error instanceof Error
      ? error.message
      : "Check the names and terms.";
  }
}
