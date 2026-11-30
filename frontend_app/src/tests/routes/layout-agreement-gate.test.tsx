import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { LayoutContent } from "@/routes/_layout";

const mocks = vi.hoisted(() => ({
  isOnline: true,
}));

vi.mock("@tanstack/react-router", () => ({
  createFileRoute: () => (options: object) => ({ options }),
  Outlet: () => <div>Record &amp; upload flow</div>,
}));

vi.mock("@/components/app-sidebar", () => ({
  AppSidebar: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));
vi.mock("@/components/development-server-banner", () => ({
  DevelopmentServerBanner: () => null,
}));
vi.mock("@/components/pwa/InstallAppPrompt", () => ({
  InstallAppPrompt: () => null,
}));
vi.mock("@/components/theme-toggle", () => ({ ThemeToggle: () => null }));
vi.mock("@/features/announcements/ui/AnnouncementPopover", () => ({
  AnnouncementPopover: () => null,
}));
vi.mock("@/components/pwa/OfflinePreparation", () => ({
  OfflinePreparation: () => null,
}));
vi.mock("@/components/pwa/OfflineIndicator", () => ({
  OfflineIndicator: () => null,
}));
vi.mock("@/components/business-unit-selection-dialog", () => ({
  BusinessUnitSelectionDialog: () => null,
}));
vi.mock("@/components/app-tutorial-modal", () => ({
  AppTutorialModal: () => null,
}));
vi.mock("@/components/editor-usage-agreement-dialog", () => ({
  EditorUsageAgreementDialog: () => (
    <div role="dialog" aria-label="Editor Usage Agreement" />
  ),
}));
vi.mock("@/hooks/usePermissions", () => ({
  usePermissionGuard: () => ({
    isLoading: false,
    hasNoBusinessUnit: false,
  }),
}));
vi.mock("@/hooks/useOnlineStatus", () => ({
  useOnlineStatus: () => mocks.isOnline,
}));
vi.mock("@/shared/session/hooks/useAuthSession", () => ({
  useAuthSession: () => ({
    status: "authenticated",
    user: {
      user_id: "editor-1",
      email: "editor@example.com",
      permission: "Editor",
    },
    isFetching: false,
    refetch: vi.fn(),
  }),
}));
vi.mock("@/app/contexts/tutorial-context", () => ({
  TutorialProvider: ({ children }: { children: ReactNode }) => children,
  useTutorial: () => ({
    tutorialState: { isActive: false },
    startTutorial: vi.fn(),
    endTutorial: vi.fn(),
  }),
}));

describe("signed-in layout agreement gate", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it.each([
    ["online", true],
    ["offline", false],
  ])("keeps Record & upload available to an editor without the agreement flag %s", (_state, isOnline) => {
    mocks.isOnline = isOnline;

    render(<LayoutContent />);

    expect(screen.getByText("Record & upload flow")).toBeInTheDocument();
    expect(
      screen.queryByRole("dialog", { name: "Editor Usage Agreement" }),
    ).not.toBeInTheDocument();
  });
});
