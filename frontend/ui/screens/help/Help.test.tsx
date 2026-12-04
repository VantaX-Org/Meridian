import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { Help } from "./Help";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/help?fixture=1"); });
afterEach(() => undo());

const wrap = () => renderWithQuery(<AletheiaProvider><Help /></AletheiaProvider>);

describe("Help", () => {
  it("opens with a briefing, the services strip and release notes", async () => {
    wrap();
    expect(await screen.findByRole("heading", { level: 1, name: "Help" })).toBeTruthy();
    expect(await screen.findByText(/chapters, \d+ with a training recording/)).toBeTruthy();
    expect(await screen.findByText(/Faster ledger filters/)).toBeTruthy();
    expect(await screen.findByRole("list", { name: "Services" })).toBeTruthy();
  });

  it("searches the guide and shows an empty state when nothing matches", async () => {
    wrap();
    const box = await screen.findByLabelText("Search the guide");
    fireEvent.change(box, { target: { value: "zzzqqqxx" } });
    expect(await screen.findByText("No chapter matches")).toBeTruthy();
    fireEvent.change(box, { target: { value: "" } });
    expect((await screen.findAllByRole("button", { name: /Meridian in three minutes/ })).length).toBeGreaterThan(0);
  });

  it("opens a chapter", async () => {
    wrap();
    fireEvent.click(await screen.findByRole("button", { name: "The menu" }));
    expect(await screen.findByRole("article", { name: "The menu" })).toBeTruthy();
  });
});
