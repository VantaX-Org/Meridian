import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/insights?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);

import { ScoreLens } from "./ScoreLens";

describe("ScoreLens", () => {
  it("shows the history, configured score and dimension heat", async () => {
    mount(<ScoreLens />);
    expect(await screen.findByRole("heading", { level: 1, name: "Score lens" })).toBeTruthy();
    expect((await screen.findAllByText("Score by run", undefined, { timeout: 5000 })).length).toBeGreaterThan(0);
    expect(screen.getByText("From your configuration")).toBeTruthy();
    expect(await screen.findByText("Object by dimension", undefined, { timeout: 5000 })).toBeTruthy();
  });

  it("links to the sibling insight screens with the current one marked", async () => {
    mount(<ScoreLens />);
    const nav = await screen.findByRole("navigation", { name: "Insight screens" });
    expect(nav.querySelector("[aria-current=page]")?.textContent).toBe("Score lens");
  });
});
