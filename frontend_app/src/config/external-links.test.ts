import { afterEach, describe, expect, it, vi } from "vitest";

describe("support links", () => {
  afterEach(() => {
    delete window.__SONIC_BRIEF_CONFIG__;
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it("uses the deployed links before the build settings", async () => {
    vi.stubEnv("VITE_HELP_DOCUMENTATION_URL", "https://build.example.test/help");
    vi.stubEnv("VITE_SUPPORT_REQUEST_URL", "https://build.example.test/support");
    window.__SONIC_BRIEF_CONFIG__ = {
      links: {
        helpDocumentation: " https://deployment.example.test/help ",
        supportRequest: "https://deployment.example.test/support",
      },
    };

    const links = await import("./external-links");
    expect(links.HELP_DOCUMENTATION_URL).toBe("https://deployment.example.test/help");
    expect(links.DIGITAL_HUB_REPORT_URL).toBe("https://deployment.example.test/support");
  });

  it("falls back to configured development links and public defaults", async () => {
    vi.stubEnv("VITE_HELP_DOCUMENTATION_URL", "https://local.example.test/help");
    vi.stubEnv("VITE_SUPPORT_REQUEST_URL", "");
    window.__SONIC_BRIEF_CONFIG__ = { links: { helpDocumentation: " " } };

    const links = await import("./external-links");
    expect(links.HELP_DOCUMENTATION_URL).toBe("https://local.example.test/help");
    expect(links.DIGITAL_HUB_REPORT_URL).toBe(
      "https://github.com/mitchellrevil/community-brief/issues",
    );
  });
});
