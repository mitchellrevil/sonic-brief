import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import type { Folder, PromptTemplate } from "@/shared/data/templates";
import { CategorySelection } from "@/features/uploads/recording/CategorySelection";

const mocks = vi.hoisted(() => ({ get: vi.fn() }));

vi.mock("@/shared/api/client/httpClient", () => ({
  httpClient: { get: mocks.get },
}));
vi.mock("@/hooks/usePermissions", () => ({
  useUserPermissions: () => ({ data: { favourite_prompt_ids: [] } }),
}));
vi.mock("@/app/contexts/tutorial-context", () => ({
  useTutorialOptional: () => null,
  TUTORIAL_SAMPLE_CATEGORY: {},
  TUTORIAL_SAMPLE_SUBCATEGORY: {},
}));
vi.mock("@/lib/draft-storage", () => ({
  getAllDrafts: () => Promise.resolve([]),
  deleteDraftRecording: vi.fn(),
}));
vi.mock("@/components/ui/retention-disclaimer", () => ({
  RetentionDisclaimer: () => null,
}));
vi.mock("@/components/ui/smart-breadcrumb", () => ({
  SmartBreadcrumb: () => null,
}));

test("loads every folder page before selection and opens a meeting type in a later sub-area", async () => {
  const user = userEvent.setup();
  const folder = (
    id: string,
    name: string,
    parent_id: string | null,
  ): Folder => ({
    id,
    name,
    parent_id,
    is_business_unit: parent_id === null,
    created_at: 0,
    updated_at: 0,
  });
  const folders = [
    folder("children", "Childrens Services", null),
    ...Array.from({ length: 100 }, (_, index) =>
      folder(`other-${index}`, `Other ${String(index).padStart(3, "0")}`, null),
    ),
    folder("early-help", "Targeted Early Help", "children"),
  ];
  const template: PromptTemplate = {
    id: "case-recording",
    name: "TEH Case Recording Visit",
    folder_id: "early-help",
    prompts: {},
    pre_session_talking_points: [
      {
        fields: [
          {
            name: "attendees",
            label: "Attendees",
            type: "text",
            transcription_hint: true,
          },
        ],
      },
    ],
    in_session_talking_points: [],
    analysis_workflow: "standard",
    visibility: "all",
    speaker_identification_enabled: false,
    recording_disclaimer_enabled: false,
    created_at: 0,
    updated_at: 0,
  };
  let releaseLaterFolders!: () => void;
  const laterFolders = new Promise<void>((resolve) => {
    releaseLaterFolders = resolve;
  });
  mocks.get.mockImplementation(async (url, { params }) => {
    const { limit, offset } = params;
    if (url.endsWith("/folders")) {
      if (offset > 0) await laterFolders;
      const items = folders.slice(offset, offset + limit);
      return {
        data: {
          items,
          total: folders.length,
          limit,
          offset,
          has_more: offset + items.length < folders.length,
        },
      };
    }
    const items = params.folder_id === "early-help" ? [template] : [];
    return {
      data: { items, total: items.length, limit, offset, has_more: false },
    };
  });
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const onSelectionComplete = vi.fn();
  render(
    <QueryClientProvider client={queryClient}>
      <CategorySelection onSelectionComplete={onSelectionComplete} />
    </QueryClientProvider>,
  );

  await waitFor(() =>
    expect(mocks.get).toHaveBeenCalledWith(
      expect.stringContaining("/folders"),
      expect.objectContaining({
        params: { view: "runtime", limit: 100, offset: 100 },
      }),
    ),
  );
  expect(screen.getByText("Loading configuration...")).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: /Childrens Services/ }),
  ).toBeNull();

  await act(() => releaseLaterFolders());
  await user.click(
    await screen.findByRole("button", { name: /Childrens Services/ }),
  );
  await user.click(
    await screen.findByRole("button", { name: "Targeted Early Help" }),
  );
  await user.click(
    await screen.findByRole("button", {
      name: /TEH Case Recording Visit.*Click to select/,
    }),
  );
  expect(screen.getByText("Session Details")).toBeInTheDocument();
  const hints = screen.getByRole("textbox", {
    name: "Attendees",
  });
  await user.type(hints, "Jane Smith, Athersley");
  await user.click(screen.getByRole("button", { name: /Continue/ }));
  await waitFor(() =>
    expect(onSelectionComplete).toHaveBeenCalledWith(
      "early-help",
      "case-recording",
      "Targeted Early Help",
      "TEH Case Recording Visit",
      { attendees: "Jane Smith, Athersley" },
      template,
    ),
  );
  queryClient.clear();
});
