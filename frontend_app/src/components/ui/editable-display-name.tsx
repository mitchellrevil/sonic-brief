import { useState } from "react";
import { Check, Edit3, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export interface EditableDisplayNameProps {
  displayName: string;
  onSave: (displayName: string) => void | Promise<void>;
  className?: string;
  inputClassName?: string;
  showEditIcon?: boolean;
}

export function EditableDisplayName({
  displayName,
  onSave,
  className = "",
  inputClassName = "",
  showEditIcon = true,
}: EditableDisplayNameProps) {
  const [isEditing, setIsEditing] = useState(false);
  const [editValue, setEditValue] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);

  const handleStartEdit = () => {
    setEditValue(displayName);
    setSaveFailed(false);
    setIsEditing(true);
  };

  const handleSave = () => {
    if (isSaving) return;
    const nextValue = editValue.trim();
    if (nextValue && nextValue !== displayName) {
      setIsSaving(true);
      setSaveFailed(false);
      Promise.resolve().then(() => onSave(nextValue)).then(
        () => {
          setIsSaving(false);
          setIsEditing(false);
        },
        () => {
          // The caller owns error reporting. Retain the draft for retry.
          setIsSaving(false);
          setSaveFailed(true);
        },
      );
    } else {
      setIsEditing(false);
    }
  };

  const handleCancel = () => {
    if (isSaving) return;
    setEditValue("");
    setIsEditing(false);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter") {
      handleSave();
    } else if (e.key === "Escape") {
      handleCancel();
    }
  };

  if (isEditing) {
    return (
      <div className={`flex items-center gap-2 ${className}`}>
        <Input
          aria-label="Display name"
          aria-invalid={saveFailed}
          disabled={isSaving}
          value={editValue}
          onChange={(e) => setEditValue(e.target.value)}
          onKeyDown={handleKeyDown}
          className={`h-8 border-border bg-background text-sm text-foreground ${inputClassName}`}
          autoFocus
          maxLength={255}
        />
        <Button
          size="sm"
          variant="ghost"
          onClick={handleSave}
          aria-label="Save name"
          disabled={isSaving}
          className="h-8 w-8 p-0"
        >
          <Check className="h-4 w-4" />
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={handleCancel}
          aria-label="Cancel name edit"
          disabled={isSaving}
          className="h-8 w-8 p-0"
        >
          <X className="h-4 w-4" />
        </Button>
      </div>
    );
  }

  return (
    <div className={`flex items-center gap-2 group ${className}`}>
      <span className="truncate">{displayName}</span>
      {showEditIcon && (
        <Button
          size="sm"
          variant="ghost"
          onClick={handleStartEdit}
          aria-label={`Edit name: ${displayName}`}
          className="h-6 w-6 p-0 opacity-0 group-hover:opacity-100 transition-opacity"
        >
          <Edit3 className="h-3 w-3" />
        </Button>
      )}
    </div>
  );
}
