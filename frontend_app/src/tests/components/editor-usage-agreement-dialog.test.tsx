import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { EditorUsageAgreementDialog } from "@/components/editor-usage-agreement-dialog";
import * as sessionApi from "@/shared/session/data/api";
import { authSessionQueryKey } from "@/shared/session/data/queries";
import { renderWithProviders } from "@/tests/test-utils";

describe("EditorUsageAgreementDialog", () => {
  it("requires agreement and persists it to the authenticated account", async () => {
    const user = userEvent.setup();
    const acknowledge = vi
      .spyOn(sessionApi, "acknowledgeEditorUsageAgreement")
      .mockResolvedValue({
        editor_usage_agreement_accepted: true,
        editor_usage_agreement_accepted_at: "2026-11-01T12:00:00+00:00",
      });
    const { queryClient } = renderWithProviders(
      <EditorUsageAgreementDialog />,
      {
        auth: {
          isAuthenticated: true,
          user: { email: "editor@example.com", permission: "Editor" },
        },
      },
    );

    expect(
      screen.getByRole("heading", { name: "Editor Usage Agreement" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/use a placeholder such as/i)).toBeInTheDocument();
    expect(
      screen.getByText(/Information Governance \(IG\).*GDPR/i),
    ).toBeInTheDocument();

    const agreeCheckbox = screen.getByRole("checkbox");
    const continueButton = screen.getByRole("button", { name: "Continue" });
    expect(continueButton).toBeDisabled();

    await user.click(agreeCheckbox);
    expect(continueButton).toBeEnabled();
    await user.click(continueButton);

    await waitFor(() => {
      expect(acknowledge).toHaveBeenCalledOnce();
      expect(
        queryClient.getQueryData<{
          editor_usage_agreement_accepted: boolean;
        }>(authSessionQueryKey)?.editor_usage_agreement_accepted,
      ).toBe(true);
    });

    acknowledge.mockRestore();
  });
});
