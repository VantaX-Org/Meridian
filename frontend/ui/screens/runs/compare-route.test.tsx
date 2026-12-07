import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, StageScore, ToastHost } from "@/ui/kit";
import { CompareRoute } from "./CompareRoute";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/runs/compare?fixture=1"); });
afterEach(() => undo());

describe("StageScore", () => {
  it("shows the rounded score and named dots", () => {
    render(<StageScore value={71.6} label="Portfolio score" naLabel="n/a" fieldLabel="Objects" field={[{ id: "a", label: "Material master", tone: "go" }]} />);
    expect(screen.getByTestId("stage-score").textContent).toBe("72");
    expect(screen.getByRole("img", { name: "Material master" })).toBeTruthy();
  });
  it("shows n/a without a score", () => {
    render(<StageScore value={null} label="Score" naLabel="n/a" field={[]} fieldLabel="Objects" />);
    expect(screen.getByTestId("stage-score").textContent).toBe("n/a");
  });
});

describe("/runs/compare", () => {
  it("compares the newest two runs when none are named and offers the owner summary", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><CompareRoute a={null} b={null} /></ToastHost></AletheiaProvider>);
    const send = await screen.findByRole("button", { name: "Send summary to owners" }, { timeout: 5000 });
    fireEvent.click(send);
    expect(await screen.findByText("Send the summary to owners?")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1 })).toBeTruthy();
  });
});
