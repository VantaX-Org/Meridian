import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as design from "@/lib/api/v2/design";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { DesignTab } from "./DesignTab";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ID = "a1b2c3d4-0001-4000-8000-000000000001";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><DesignTab id={ID} /></ToastHost></AletheiaProvider>);

describe("DesignTab", () => {
  it("shows the design and queues a fresh read", async () => {
    const read = vi.spyOn(design, "discoverDesign");
    mount();
    expect(await screen.findByText("Source design")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Read source design" }));
    await waitFor(() => expect(read).toHaveBeenCalledWith(ID));
    expect(await screen.findByText("Source design read queued.")).toBeTruthy();
  });

  it("says when no table matches", async () => {
    vi.spyOn(design, "getDesignTables").mockResolvedValue({ items: [] } as unknown as Awaited<ReturnType<typeof design.getDesignTables>>);
    mount();
    expect(await screen.findByText("No tables match.")).toBeTruthy();
  });

  it("falls back to the empty state when the read fails", async () => {
    vi.spyOn(design, "getDesign").mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("No source design yet")).toBeTruthy();
  });
});
