import { Download, FileText } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardTitle } from "@/components/ui/card";

interface SourceFileCardProps {
  name: string;
  metadata?: string;
  onDownload?: () => void;
  navigation?: ReactNode;
  leading?: ReactNode;
  action?: ReactNode;
  children?: ReactNode;
}

export function SourceFileCard({
  name,
  metadata,
  onDownload,
  navigation,
  leading,
  action,
  children,
}: SourceFileCardProps) {
  return (
    <Card
      role="region"
      aria-label="Source file"
      className="border-border/50 bg-card/50 @container w-full min-w-0 backdrop-blur-sm"
    >
      <CardHeader className="flex-row flex-wrap items-center gap-2 space-y-0 p-3 @min-[28rem]:flex-nowrap @min-[28rem]:gap-3 sm:p-4">
        {leading ?? (
          <span className="bg-muted text-foreground hidden size-10 @min-[28rem]:grid shrink-0 place-items-center rounded-full">
            <FileText aria-hidden="true" className="size-4" />
          </span>
        )}
        <CardTitle className="min-w-0 flex-1 text-sm sm:text-base">
          <span className="block max-w-2xl truncate" title={name}>
            {name}
          </span>
        </CardTitle>
        {metadata && (
          <span className="text-muted-foreground hidden shrink-0 text-xs tabular-nums @min-[28rem]:inline sm:text-sm">
            {metadata}
          </span>
        )}
        <div className="ml-auto flex shrink-0 items-center justify-end gap-2 max-[479px]:gap-1.5">
          {navigation}
          {onDownload && (
            <Button
              onClick={onDownload}
              aria-label={`Download ${name}`}
              variant="outline"
              size="sm"
              className="h-8 shrink-0 gap-2"
            >
              <Download className="size-4" />
              Download
            </Button>
          )}
          {action}
        </div>
      </CardHeader>
      {children}
    </Card>
  );
}
