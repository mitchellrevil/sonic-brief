import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";

export function ViewerPager({ item, index, count, label, onChange }: {
  item: string;
  index: number;
  count: number;
  label: string;
  onChange: (index: number) => void;
}) {
  return (
    <div className="bg-background/50 flex h-8 flex-shrink-0 items-center rounded-md border">
      <Button
        variant="ghost"
        size="sm"
        onClick={() => onChange(index - 1)}
        disabled={index <= 0}
        aria-label={`Previous ${item}`}
        className="h-8 w-8 px-0 hover:bg-transparent"
      >
        <ChevronLeft className="h-3.5 w-3.5 sm:h-4 sm:w-4" />
      </Button>
      <span aria-live="polite" title={label} className="text-muted-foreground max-w-40 truncate px-1.5 text-xs sm:max-w-64 sm:px-2">
        {label}
      </span>
      <Button
        variant="ghost"
        size="sm"
        onClick={() => onChange(index + 1)}
        disabled={index >= count - 1}
        aria-label={`Next ${item}`}
        className="h-8 w-8 px-0 hover:bg-transparent"
      >
        <ChevronRight className="h-3.5 w-3.5 sm:h-4 sm:w-4" />
      </Button>
    </div>
  );
}
