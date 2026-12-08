import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import * as discovery from "@/lib/api/v2/discovery";
import { ProcessesScreen } from "./ProcessesScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/discovery", async (orig) => ({ ...(await orig<typeof discovery>()), getCatalogue: vi.fn(), startDiscovery: vi.fn() }));

const real = await vi.importActual<typeof discovery>("@/lib/api/v2/discovery");

beforeEach(() => {
  stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm/processes?fixture=1");
  vi.mocked(discovery.getCatalogue).mockReset().mockImplementation(real.getCatalogue);
  vi.mocked(discovery.startDiscovery).mockReset().mockResolvedValue({} as Awaited<ReturnType<typeof discovery.startDiscovery>>);
});

const show = () => renderWithQuery(<AletheiaProvider><ProcessesScreen /></AletheiaProvider>);

describe("ProcessesScreen", () => {
  it("lists the processes of the system and starts a discovery", async () => {
    show();
    expect(await screen.findByRole("group", { name: "Systems catalogue" })).toBeTruthy();
    const btn = screen.getByRole("button", { name: "Discover this process" }) as HTMLButtonElement;
    await waitFor(() => expect(btn.disabled).toBe(false));
    fireEvent.click(btn);
    await waitFor(() => expect(discovery.startDiscovery).toHaveBeenCalledWith(expect.any(String), [expect.any(String)], "full"));
  });

  it("says when the system has no processes", async () => {
    vi.mocked(discovery.getCatalogue).mockResolvedValue([]);
    show();
    expect(await screen.findByText("No processes in this system")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Discover this process" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows an error and retries", async () => {
    vi.mocked(discovery.getCatalogue).mockRejectedValueOnce(new Error("down"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("group", { name: "Systems catalogue" })).toBeTruthy();
  });
});
