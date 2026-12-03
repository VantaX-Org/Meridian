import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import type { ReactElement } from "react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { FixScreen } from "./FixScreen";
import { Triage } from "../Triage";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/work?fixture=1"); });
afterEach(() => undo());

const wrap = (el: ReactElement) => renderWithQuery(<AletheiaProvider><SheetHost sheets={SHEETS} closeLabel="Close">{el}</SheetHost></AletheiaProvider>);

describe("clean screen keeps the page header contract", () => {
  it("the fix screen has one page header with its run line as context", async () => {
    const { container } = wrap(<FixScreen />);
    expect(await screen.findByRole("heading", { level: 1, name: "Fix records" })).toBeTruthy();
    expect(container.querySelectorAll("h1").length).toBe(1);
    expect(screen.getByTestId("run-line")).toBeTruthy();
  });

  it("inside an object tab the fix screen adds no second page title", () => {
    const { container } = wrap(<FixScreen scope="material_master" />);
    expect(container.querySelector("h1")).toBeNull();
    expect(screen.getByTestId("run-line")).toBeTruthy();
  });

  it("triage in the side sheet has no page header of its own", () => {
    const { container } = wrap(<Triage inSheet />);
    expect(container.querySelector("h1")).toBeNull();
    expect(container.textContent).toContain("Who must act next, latest first");
  });
});
