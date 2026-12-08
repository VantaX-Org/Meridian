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

import { Agreement } from "./Agreement";

describe("Agreement", () => {
  it("shows the score tiles and the fields, and offers the upload", async () => {
    wrap(<Agreement id={id(499)} />);
    expect(await screen.findByRole("heading", { level: 1, name: "Agreement with the cleaned file" })).toBeTruthy();
    expect(await screen.findByText("By field", undefined, { timeout: 5000 })).toBeTruthy();
    expect(screen.getAllByText("Agree").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Upload cleaned file" })).toBeTruthy();
  });
});
