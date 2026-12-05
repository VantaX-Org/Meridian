import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { Setup } from "./Setup";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/setup?fixture=1"); });
afterEach(() => undo());

describe("Setup in fixture mode", () => {
  it("walks licence, system, objects and the first pull", async () => {
    renderWithQuery(<AletheiaProvider><Setup /></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1, name: "Set up Meridian" })).toBeTruthy();
    await screen.findByLabelText("Licensed objects");
    fireEvent.click(screen.getAllByRole("button", { name: "Confirm licence" }).at(-1)!);
    expect(await screen.findByText("Use a connected system")).toBeTruthy();
    fireEvent.click((await screen.findByText("Use a connected system")).closest("section")!.querySelector("button")!);
    const boxes = await screen.findAllByRole("checkbox");
    expect(boxes.length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Material master/).length).toBeGreaterThan(0);
    fireEvent.click(boxes[0]!);
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(await screen.findByRole("button", { name: "Start the first pull" }));
    expect((await screen.findAllByText(/Pulling|queued|finished/)).length).toBeGreaterThan(0);
  });
});

describe("Setup without permission", () => {
  it("says who to ask", async () => {
    window.history.replaceState(null, "", "/setup?fixture=1&role=viewer");
    renderWithQuery(<AletheiaProvider><Setup /></AletheiaProvider>);
    expect(await screen.findByText("You cannot set up systems")).toBeTruthy();
  });
});
