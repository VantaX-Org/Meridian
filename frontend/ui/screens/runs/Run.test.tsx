import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const id = (n: number) => `f0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/runs?fixture=1"); });
afterEach(() => undo());
const wrap = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider><ToastHost>{ui}</ToastHost></AletheiaProvider>);

import { Run } from "./Run";

describe("Run", () => {
  it("shows the run, its steps and the downloads", async () => {
    wrap(<Run id={id(499)} />);
    expect(await screen.findByRole("heading", { level: 1 }, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Download the steps" }, { timeout: 5000 })).toBeTruthy();
    expect(screen.getAllByText("Steps").length).toBeGreaterThan(0);
  });
  it("opens the configuration tab", async () => {
    window.history.replaceState(null, "", `/run/${id(499)}?tab=config&fixture=1`);
    wrap(<Run id={id(499)} />);
    expect(await screen.findByRole("button", { name: "Export configuration matches" }, { timeout: 5000 })).toBeTruthy();
  });
  it("shows the carried decisions in shadow mode and the replays card, and offers Replay this run", async () => {
    wrap(<Run id={id(499)} />);
    expect(await screen.findByText("Shadow: nothing was changed", {}, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Replays" }, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByText("Identical to the original run", {}, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: "Replay this run", hidden: true })).toBeTruthy();
  });
});
