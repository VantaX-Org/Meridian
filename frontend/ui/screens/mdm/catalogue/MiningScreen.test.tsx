import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import * as mining from "@/lib/api/v2/mining";
import * as runs from "@/lib/api/v2/runs";
import { MiningScreen } from "./MiningScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/mining", async (orig) => ({ ...(await orig<typeof mining>()), getDuplicates: vi.fn(), runMining: vi.fn() }));
vi.mock("@/lib/api/v2/runs", async (orig) => ({ ...(await orig<typeof runs>()), getVersionsPage: vi.fn() }));

const real = await vi.importActual<typeof mining>("@/lib/api/v2/mining");
const realRuns = await vi.importActual<typeof runs>("@/lib/api/v2/runs");

beforeEach(() => {
  stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm/mining?fixture=1");
  vi.mocked(mining.getDuplicates).mockReset().mockImplementation(real.getDuplicates);
  vi.mocked(mining.runMining).mockReset().mockResolvedValue({} as Awaited<ReturnType<typeof mining.runMining>>);
  vi.mocked(runs.getVersionsPage).mockReset().mockImplementation(realRuns.getVersionsPage);
});

const show = () => renderWithQuery(<AletheiaProvider><MiningScreen /></AletheiaProvider>);

describe("MiningScreen", () => {
  it("lists duplicates and mines the latest run", async () => {
    show();
    expect(await screen.findByRole("group", { name: "Duplicates" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Mine the latest run" }));
    await waitFor(() => expect(runs.getVersionsPage).toHaveBeenCalledWith({ limit: 1 }));
    await waitFor(() => expect(mining.runMining).toHaveBeenCalledWith(expect.any(String), expect.any(Array)));
  });

  it("does not mine when there is no run", async () => {
    vi.mocked(runs.getVersionsPage).mockResolvedValueOnce({ versions: [] } as unknown as Awaited<ReturnType<typeof runs.getVersionsPage>>);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Mine the latest run" }));
    await waitFor(() => expect(runs.getVersionsPage).toHaveBeenCalled());
    expect(mining.runMining).not.toHaveBeenCalled();
  });

  it("says when no duplicates are found", async () => {
    vi.mocked(mining.getDuplicates).mockResolvedValueOnce([]);
    show();
    expect(await screen.findByText("No duplicates found")).toBeTruthy();
  });

  it("shows an error and retries", async () => {
    vi.mocked(mining.getDuplicates).mockRejectedValueOnce(new Error("down"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("group", { name: "Duplicates" })).toBeTruthy();
  });
});
