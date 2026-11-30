import { createElement } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createRoot } from "react-dom/client";

import { ActivityDashboard } from "../../src/features/analytics/ui/ActivityDashboard";

export function mountExplorer(isAdmin: boolean) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const root = createRoot(document.getElementById("root")!);
  const render = (days: number) =>
    root.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(ActivityDashboard, {
          days,
          isAdmin,
          businessUnitId: "unit-a",
        }),
      ),
    );
  render(30);
  return render;
}
