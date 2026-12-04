import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { resetFindingsFixture } from "@/lib/api/v2/fixtures/findings";
import { FindingsBoard } from "./FindingsBoard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); resetFindingsFixture(); window.history.replaceState(null, "", "/work/findings?fixture=1"); });
afterEach(() => undo());

describe("FindingsBoard", () => {
  it("lists failing rules, opens a group and asks before accepting all", async () => {
    renderWithQuery(<AletheiaProvider><FindingsBoard /></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1, name: "Findings" })).toBeTruthy();
    const table = await screen.findByRole("group", { name: "Findings" });
    await waitFor(() => expect(table.querySelectorAll("tbody tr").length).toBeGreaterThan(0));
    fireEvent.click(table.querySelectorAll("tbody tr")[0] as HTMLElement);
    fireEvent.click(await screen.findByRole("button", { name: /^Accept all \d+$/ }));
    expect(await screen.findByText(/^Accept \d+ proposed fixes\?$/)).toBeTruthy();
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });
});
