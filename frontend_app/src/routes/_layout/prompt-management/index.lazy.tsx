import { createLazyFileRoute } from "@tanstack/react-router";
import { PermissionGuard } from "@/components/auth/PermissionGuard";
import { EditorUsageAgreementDialog } from "@/components/editor-usage-agreement-dialog";
import { MotionDiv } from "@/components/ui/motion";
import { PromptManagementPage } from "@/features/prompt-management/pages/PromptManagementPage";
import { fadeInUp } from "@/lib/motion";
import { useAuthSession } from "@/shared/session/hooks/useAuthSession";
import { PermissionLevel, hasPermissionLevel } from "@/types/permissions";

export const Route = createLazyFileRoute("/_layout/prompt-management/")({
  component: PromptManagementRoute,
});

function PromptManagementRoute() {
  const { user } = useAuthSession();
  const needsEditorUsageAgreement =
    user !== null &&
    hasPermissionLevel(user.permission, PermissionLevel.EDITOR) &&
    user.editor_usage_agreement_accepted !== true;

  return (
    <>
      <PermissionGuard requiredPermission={PermissionLevel.EDITOR}>
        <MotionDiv
          className="h-full flex-1"
          variants={fadeInUp}
          initial="hidden"
          animate="visible"
        >
          <PromptManagementPage />
        </MotionDiv>
      </PermissionGuard>
      {needsEditorUsageAgreement && <EditorUsageAgreementDialog />}
    </>
  );
}
