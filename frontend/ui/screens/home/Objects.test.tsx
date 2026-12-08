import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { Objects } from "./Objects";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());

describe("Objects", () => {
  it("lists objects and shows the empty state for a search with no match", async () => {
    window.history.replaceState(null, "", "/o?fixture=1");
    renderWithQuery(<AletheiaProvider><ToastHost><Objects /></ToastHost></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    await waitFor(() => expect(screen.getAllByRole("row").length).toBeGreaterThan(1));
    fireEvent.change(screen.getByRole("searchbox", { name: "Search objects" }), { target: { value: "zzzz-no-such" } });
    expect(await screen.findByText("No object matches")).toBeTruthy();
  });
});
