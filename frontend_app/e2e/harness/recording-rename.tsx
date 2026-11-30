import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import {
  Outlet,
  RouterProvider,
  createRootRoute,
  createRoute,
  createRouter,
} from "@tanstack/react-router";
import { createRoot } from "react-dom/client";
import { Toaster } from "sonner";

import { queryClient } from "../../src/app/providers/query-client";
import {
  getAudioRecordingQuery,
  getAudioRecordingsQuery,
} from "../../src/features/recordings/data/queries";
import { AudioRecordingCard } from "../../src/features/recordings/ui/AudioRecordingCard";
import { RecordingHeader } from "../../src/features/recordings/ui/RecordingDetails/RecordingHeader";

// This harness isolates browser navigation and real recording presentation/query
// entry points from login, tutorial and media playback (covered by their suites).
function List() {
  const { data } = useQuery(getAudioRecordingsQuery());
  return (
    <main>
      <h1>My Files</h1>
      {data?.jobs.map((recording) => (
        <AudioRecordingCard
          key={recording.id}
          recording={recording}
          detailsFrom="files"
        />
      ))}
    </main>
  );
}
function Detail() {
  const { id } = details.useParams();
  const { data } = useQuery(getAudioRecordingQuery(id));
  return (
    <main>
      {data && <RecordingHeader recording={data} isTinyScreen={false} />}
    </main>
  );
}
const rootRoute = createRootRoute({
  component: () => (
    <>
      <Outlet />
      <Toaster />
    </>
  ),
});
const list = createRoute({
  getParentRoute: () => rootRoute,
  path: "/audio-recordings",
  component: List,
});
const details = createRoute({
  getParentRoute: () => rootRoute,
  path: "/audio-recordings/$id",
  component: Detail,
});

export async function mountRecordingRename() {
  // Prime a detail read as well as the mounted list, so navigation exercises an
  // existing cache entry rather than always succeeding on a cache miss.
  await queryClient.prefetchQuery(getAudioRecordingQuery("rename-target"));
  const router = createRouter({
    routeTree: rootRoute.addChildren([list, details]),
  });
  createRoot(document.getElementById("root")!).render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}
