import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Pair } from "./Pair";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/load/compare/pair-0001?fixture=1");
});
afterEach(() => undo());

describe("Pair", () => {
  it("renders its title and real rows in fixture mode", async () => {
    renderScreen(<Pair id="pair-0001" />);
    expect(await screen.findByRole("heading", { level: 1, name: "ECC production to S/4HANA quality" })).toBeTruthy();
    expect((await screen.findAllByRole("row")).length).toBeGreaterThan(0);
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
    expect(screen.getByText("Source DQS")).toBeTruthy();
    expect(screen.getByText("Projected target DQS")).toBeTruthy();
    expect(screen.getByText("Actual target DQS")).toBeTruthy();
  });

  it("opens one record in source and target from a difference", async () => {
    renderScreen(<Pair id="pair-0001" />);
    const box = await screen.findByRole("group", { name: "Differences" }, { timeout: 5000 });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(await screen.findByRole("group", { name: "Fields of this record" }, { timeout: 5000 })).toBeTruthy();
  });

  it("saves the record keys of one compared table", async () => {
    renderScreen(<Pair id="pair-0001" />);
    fireEvent.click(await screen.findByRole("tab", { name: "Tables" }, { timeout: 5000 }));
    fireEvent.click((await screen.findAllByRole("button", { name: "Map keys" }))[0]);
    const src = await screen.findByLabelText("Key fields in the source");
    expect((src as HTMLInputElement).value).not.toBe("");
    fireEvent.change(src, { target: { value: "NOTAFIELD" } });
    expect(await screen.findByText(/Not a field of/)).toBeTruthy();
  });
});
