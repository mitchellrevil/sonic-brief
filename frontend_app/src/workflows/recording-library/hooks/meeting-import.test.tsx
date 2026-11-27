import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import { useMeetingImports } from "./useMeetingImports";
import type { PropsWithChildren } from "react";
import type * as TeamsApi from "@/features/teams/data/api";
import type * as MsalConfig from "@/shared/session/config/msal";
import { useMediaUpload } from "@/features/uploads/media/hooks/useMediaUpload";

const fixture = vi.hoisted(() => ({
  meeting: {
    id: "meeting-1", subject: "Weekly review", organizer: "Alex",
    organizerEmail: "alex@example.test", startDateTime: "2026-09-09T09:00:00Z",
    endDateTime: "2026-09-09T10:00:00Z", joinUrl: "https://teams.microsoft.com/meeting-1",
    transcriptIds: ["transcript-1"],
  },
}));
vi.mock("@/shared/session/hooks/useAuthSession", () => ({
  useAuthSession: () => ({ user: { user_id: "user-1", auth_source: "entra" }, isLoading: false }),
}));
vi.mock("@/shared/session/hooks/useMicrosoftAccessToken", () => ({
  useMicrosoftGraphToken: () => ({ accessToken: "graph", getAccessToken: () => Promise.resolve("graph"), isLoading: false, error: null }),
}));
vi.mock("@/shared/session/config/msal", async (original) => ({
  ...await original<typeof MsalConfig>(), isMicrosoftAuthConfigured: true,
}));
vi.mock("@/shared/session/lib/auth-token", () => ({
  getAccessToken: () => Promise.resolve(null), AuthInteractionRequiredError: class extends Error {},
}));
vi.mock("@/features/teams/data/api", async (original) => ({
  ...await original<typeof TeamsApi>(),
  getRecentTeamsMeetingCandidates: () => Promise.resolve([fixture.meeting]),
  getMeetingMedia: () => Promise.resolve(fixture.meeting),
  downloadTeamsTranscript: () => Promise.resolve({
    file: new File(["WEBVTT\n\n00:00.000 --> 00:01.000\nHello"], "weekly_review.vtt", { type: "text/vtt" }),
    transcriptCount: 1, hasSpeakerAttribution: true, source: "transcript",
  }),
}));
vi.mock("@/shared/data/templates", () => ({
  useTemplates: () => ({ folders: [], templates: [], isLoading: false, getTemplatesForFolder: () => [] }),
}));

const server = setupServer();
const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
const wrapper = ({ children }: PropsWithChildren) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterAll(() => server.close());
afterEach(() => { cleanup(); client.clear(); server.resetHandlers(); });

it.each([200, 403])("carries a selected Teams transcript through HTTP upload and recording reconciliation (HTTP %s)", async (status) => {
  const saved = { id: "imported-job", teams_event_id: fixture.meeting.id, status: "queued", created_at: "2026-09-10T09:00:00Z" };
  let accepted = false;
  let uploaded = false;
  server.use(
    http.get("*/api/v1/jobs/teams-imports", () => HttpResponse.json(accepted ? [saved] : [])),
    http.post("*/api/v1/upload/request-token", () => new HttpResponse(null, { status: 404 })),
    http.post("*/api/v1/jobs", async ({ request }) => {
      const body = await request.formData();
      expect(body.get("teams_event_id")).toBe(fixture.meeting.id);
      expect(body.get("prompt_category_id")).toBe("category");
      expect(body.get("prompt_subcategory_id")).toBe("template");
      const file = body.get("file") as File;
      expect(file.name).toBe("weekly_review.vtt");
      expect(await file.text()).toContain("WEBVTT");
      uploaded = true;
      if (status !== 200) return HttpResponse.json({ message: "Permission denied" }, { status });
      accepted = true;
      return HttpResponse.json({ job_id: saved.id, status: "queued" });
    }),
  );
  const { result } = renderHook(() => {
    const workflow = useMeetingImports(true);
    const selected = workflow.selectedTranscript;
    const upload = useMediaUpload({
      teamsEventId: selected?.meeting.id,
      initialMediaFile: selected?.bundle.file,
      onSuccess: (jobId) => {
        if (selected) workflow.markImported(selected.meeting, jobId, selected.bundle.file.name);
        workflow.closeTranscript();
      },
    });
    return { workflow, upload };
  }, { wrapper });
  await waitFor(() => expect(result.current.workflow.meetings).toHaveLength(1));
  act(() => result.current.workflow.process(fixture.meeting));
  await waitFor(() => expect(result.current.workflow.selectedTranscript).not.toBeNull());
  const mediaFile = result.current.workflow.selectedTranscript!.bundle.file;
  await act(async () => {
    await result.current.upload.onSubmit({ mediaFile, promptCategory: "category", promptSubcategory: "template" });
  });
  expect(uploaded).toBe(true);
  if (status === 200) {
    await waitFor(() => expect(result.current.workflow.importedJobs.map((job) => job.id)).toEqual([saved.id]));
    expect(result.current.upload.uploadSuccessJobId).toBe(saved.id);
    expect(result.current.workflow.selectedTranscript).toBeNull();
  } else {
    expect(result.current.workflow.importedJobs).toEqual([]);
    expect(result.current.upload.uploadSuccessJobId).toBeNull();
    expect(result.current.workflow.selectedTranscript).not.toBeNull();
  }
});
