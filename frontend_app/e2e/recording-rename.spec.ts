import { expect, test } from "@playwright/test";

test("confirmed names survive list/detail navigation in both directions", async ({
  page,
}) => {
  const errors: Array<string> = [];
  const writes: Array<unknown> = [];
  page.on("pageerror", (error) => errors.push(error.message));
  let displayname = "Before rename";
  const job = () => ({
    id: "rename-target",
    displayname,
    status: "completed",
    file_name: "meeting.wav",
    created_at: Date.now(),
    updated_at: Date.now(),
    audio_duration_seconds: 60,
  });
  await page.route("**/audio-recordings", (route) =>
    route.fulfill({
      contentType: "text/html",
      body: '<!doctype html><html><head><link rel="stylesheet" href="/src/styles.css"></head><body><div id="root"></div></body></html>',
    }),
  );
  await page.route("**/api/v1/jobs**", async (route) => {
    const request = route.request();
    if (request.method() === "PATCH") {
      const body = request.postDataJSON() as { displayname: string };
      writes.push(body);
      displayname = body.displayname;
    }
    await route.fulfill({
      json: new URL(request.url()).pathname.endsWith("/jobs")
        ? { jobs: [job()], count: 1, status: 200 }
        : { job: job() },
    });
  });
  await page.goto("/audio-recordings");
  await page.evaluate(async () => {
    const load = (path: string) => import(path);
    const refresh = await load("/@react-refresh");
    refresh.default.injectIntoGlobalHook(window);
    Object.assign(window, {
      $RefreshReg$: () => {},
      $RefreshSig$: () => (type: unknown) => type,
      __vite_plugin_react_preamble_installed__: true,
    });
    const harness = await load("/e2e/harness/recording-rename.tsx");
    await harness.mountRecordingRename();
  });
  await page.getByRole("button", { name: "Edit name: Before rename" }).click();
  await page
    .getByRole("textbox", { name: "Display name" })
    .fill("Renamed in list");
  await page.getByRole("button", { name: "Save name" }).click();
  await expect(
    page.getByRole("button", { name: "Edit name: Renamed in list" }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Open", exact: true }).click();
  await expect(page).toHaveURL(/\/audio-recordings\/rename-target/);
  await page
    .getByRole("button", { name: "Edit name: Renamed in list" })
    .click();
  await page
    .getByRole("textbox", { name: "Display name" })
    .fill("Renamed in detail");
  await page.getByRole("textbox", { name: "Display name" }).press("Enter");
  await expect(
    page.getByRole("button", { name: "Edit name: Renamed in detail" }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: "Back to My Files", exact: true })
    .click();
  await expect(page).toHaveURL(/\/audio-recordings$/);
  await expect(
    page.getByRole("button", { name: "Edit name: Renamed in detail" }),
  ).toBeVisible();
  expect(writes).toEqual([
    { displayname: "Renamed in list" },
    { displayname: "Renamed in detail" },
  ]);
  expect(errors).toEqual([]);
});
