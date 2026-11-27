import { createFileRoute } from "@tanstack/react-router";
import { MotionDiv } from "@/components/ui/motion";
import { HelpPage } from "@/features/help/ui/HelpPage";
import { fadeInUp } from "@/lib/motion";

export const Route = createFileRoute("/_layout/help/")({
  component: HelpRoute,
});

function HelpRoute() {
  return (
    <MotionDiv variants={fadeInUp} initial="hidden" animate="visible">
      <HelpPage />
    </MotionDiv>
  );
}