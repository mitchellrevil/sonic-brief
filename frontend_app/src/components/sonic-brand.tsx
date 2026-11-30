import { cn } from "@/lib/utils";

interface SonicBrandProps {
  compact?: boolean;
  className?: string;
}

export function SonicBrand({ compact = false, className }: SonicBrandProps) {
  if (compact) {
    return (
      <span
        role="img"
        aria-label="Sonic Brief"
        className={cn(
          "text-sidebar-foreground block h-9 w-4 shrink-0 bg-current [mask-image:url('/sonic-mark.svg')] [mask-position:center] [mask-repeat:no-repeat] [mask-size:contain]",
          className,
        )}
      />
    );
  }

  return (
    <img
      src="/sidebar-brand.svg"
      alt="Sonic Brief"
      className={cn("h-[4.5rem] w-40 shrink-0 object-contain", className)}
    />
  );
}
