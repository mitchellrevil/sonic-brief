import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import * as usersApi from "@/features/users/data/api";
import { PermissionLevel } from "@/types/permissions";
import { SecurityTab } from "@/features/users/ui/user-details/SecurityTab";
import { renderWithProviders } from "@/tests/test-utils";

vi.mock("@/features/users/ui/user-details/BusinessUnitAssignment", () => ({
  BusinessUnitAssignment: () => null,
}));

describe("SecurityTab", () => {
  it("resets an accepted user's agreement", async () => {
    const user = userEvent.setup();
    const resetAgreement = vi
      .spyOn(usersApi, "resetEditorUsageAgreement")
      .mockResolvedValue({
        editor_usage_agreement_accepted: false,
        editor_usage_agreement_accepted_at: null,
      });

    renderWithProviders(
      <SecurityTab
        user={{
          id: "editor-1",
          name: "Editor One",
          email: "editor@example.com",
          permission: PermissionLevel.EDITOR,
          editor_usage_agreement_accepted: true,
          editor_usage_agreement_accepted_at: "2026-11-01T12:00:00+00:00",
        }}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Reset agreement" }));

    await waitFor(() => {
      expect(resetAgreement).toHaveBeenCalledOnce();
      expect(resetAgreement).toHaveBeenCalledWith("editor-1");
    });

    resetAgreement.mockRestore();
  });
});
