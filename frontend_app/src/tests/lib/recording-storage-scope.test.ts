import { beforeEach, describe, expect, it, vi } from "vitest";

const getRememberedUser = vi.fn();

vi.mock("@/lib/offline-template-store", () => ({ getRememberedUser }));

describe("recording storage account scope", () => {
  beforeEach(() => {
    vi.resetModules();
    getRememberedUser.mockReset();
  });

  it("uses distinct database names for different signed-in accounts", async () => {
    const { recordingDatabaseName } = await import("@/lib/recording-storage-scope");

    getRememberedUser.mockReturnValueOnce({ user_id: "user-a" });
    const firstAccount = recordingDatabaseName("SonicBriefDrafts");
    getRememberedUser.mockReturnValueOnce({ user_id: "user-b" });
    const secondAccount = recordingDatabaseName("SonicBriefDrafts");

    expect(firstAccount).toBe("SonicBriefDrafts:user-a");
    expect(secondAccount).toBe("SonicBriefDrafts:user-b");
    expect(secondAccount).not.toBe(firstAccount);
  });

  it("refuses access when no remembered account exists", async () => {
    const { recordingDatabaseName } = await import("@/lib/recording-storage-scope");
    getRememberedUser.mockReturnValue(null);

    expect(() => recordingDatabaseName("SonicBriefUploadQueue")).toThrow(
      "Sign in before accessing saved recordings.",
    );
  });
});
