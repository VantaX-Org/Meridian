import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { resetStewardQueueFixture } from "@/lib/api/v2/fixtures/steward-queue";
import { StewardBoard } from "./StewardBoard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); resetStewardQueueFixture(); window.history.replaceState(null, "", "/people/stewardship?fixture=1"); });
afterEach(() => undo());

describe("StewardBoard", () => {
  it("shows held fixes, then allocates the unowned ones only after a confirm with the count", async () => {
    renderWithQuery(<AletheiaProvider><StewardBoard /></AletheiaProvider>);
    expect(await screen.findByRole("group", { name: "My held fixes" })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Allocate" }));
    await screen.findByRole("group", { name: "Fixes without an owner" });
    fireEvent.change(await screen.findByLabelText("Give them to"), { target: { value: "u-me" } });
    fireEvent.click(await screen.findByRole("button", { name: /^Allocate \d+ fixes$/ }));
    expect(await screen.findByText(/^Allocate \d+ fixes\?$/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Allocate" }));
    await waitFor(() => expect(screen.getByText("Everything has an owner")).toBeTruthy());
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });
});
