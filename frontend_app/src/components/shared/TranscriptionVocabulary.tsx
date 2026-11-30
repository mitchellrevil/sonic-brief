import { useId } from "react";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { vocabularyError } from "@/lib/transcription-vocabulary";

export function TranscriptionVocabulary({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  const error = vocabularyError(value);
  return (
    <div className="shrink-0 space-y-2">
      <Label htmlFor={id}>Transcription vocabulary</Label>
      <p id={`${id}-description`} className="text-muted-foreground text-sm">
        Add terms that are useful for every recording using this template. Use
        one per line or separate them with commas. Up to 100 terms, 100
        characters each.
      </p>
      <Textarea
        id={id}
        value={value}
        maxLength={10100}
        rows={4}
        placeholder={"EHCP\nSENCO\nSection 17"}
        onChange={(event) => onChange(event.target.value)}
        aria-invalid={Boolean(error)}
        aria-describedby={`${id}-description${error ? ` ${id}-error` : ""}`}
      />
      {error && (
        <p id={`${id}-error`} role="alert" className="text-destructive text-sm">
          {error}
        </p>
      )}
    </div>
  );
}
