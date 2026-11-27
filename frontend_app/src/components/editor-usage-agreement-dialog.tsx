import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import type { AuthSessionState } from "@/shared/session/data/types";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { useToast } from "@/components/ui/use-toast";
import { rememberOfflineUser } from "@/lib/offline-template-store";
import { acknowledgeEditorUsageAgreement } from "@/shared/session/data/api";
import { authSessionQueryKey } from "@/shared/session/data/queries";

export function EditorUsageAgreementDialog() {
  const [agreed, setAgreed] = useState(false);
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const acknowledgement = useMutation({
    mutationFn: acknowledgeEditorUsageAgreement,
    onSuccess: (result) => {
      const user =
        queryClient.getQueryData<AuthSessionState>(authSessionQueryKey);
      if (!user) return;

      const updatedUser = { ...user, ...result };
      queryClient.setQueryData(authSessionQueryKey, updatedUser);
      rememberOfflineUser(updatedUser);
    },
    onError: (error) => {
      toast({
        title: "Unable to save your agreement",
        description:
          error instanceof Error ? error.message : "Please try again.",
        variant: "destructive",
      });
    },
  });

  return (
    <Dialog open onOpenChange={() => {}}>
      <DialogContent
        className="sm:max-w-xl [&>button:last-child]:hidden"
        onEscapeKeyDown={(event) => event.preventDefault()}
        onPointerDownOutside={(event) => event.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>Editor Usage Agreement</DialogTitle>
          <DialogDescription>
            Please read and acknowledge these requirements before continuing.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 text-sm leading-6">
          <p>
            Templates may be reused, so don’t include personal information or
            confidential case details.
          </p>
          <p>
            Avoid names, contact details, addresses, dates of birth, or other
            details that could identify someone. Use a placeholder such as{" "}
            <code className="bg-muted rounded px-1 py-0.5">[PERSON_NAME]</code>{" "}
            instead.
          </p>
          <p>
            You must also follow all council-agreed policies and procedures,
            including Information Governance (IG) requirements and GDPR.
          </p>
        </div>

        <Label
          htmlFor="editor-usage-agreement"
          className="flex min-h-11 cursor-pointer items-start gap-3 rounded-md border border-amber-300 bg-amber-50 p-3 font-normal text-amber-950 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-100"
        >
          <Checkbox
            id="editor-usage-agreement"
            checked={agreed}
            onCheckedChange={(checked) => setAgreed(checked === true)}
            disabled={acknowledgement.isPending}
            className="mt-0.5"
          />
          <span>
            I agree to keep templates generic and not include personal or
            confidential information.
          </span>
        </Label>

        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            disabled={acknowledgement.isPending}
            onClick={() => window.location.replace("/logout")}
          >
            Sign out
          </Button>
          <Button
            type="button"
            disabled={!agreed || acknowledgement.isPending}
            onClick={() => acknowledgement.mutate()}
          >
            {acknowledgement.isPending && (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            )}
            Continue
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
