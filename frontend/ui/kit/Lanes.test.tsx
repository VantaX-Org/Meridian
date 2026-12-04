import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Lanes, type Lane } from "./Lanes";

const lanes: Lane[] = [
  { id: "a", label: "Blocked", tone: "stop", cards: [
    { id: "x", title: "Customer", href: "/o/x", code: { code: "KNA1", description: "General data in customer master" }, value: { text: "62.0", band: "critical" }, facts: ["3 blocking"], action: { label: "Open the run", href: "/load/runs/1" } },
    { id: "y", title: "Vendor", badge: { tone: "watch", label: "Due" } },
  ] },
  { id: "b", label: "Ready", tone: "go", cards: [] },
];

describe("Lanes", () => {
  it("draws one column per lane with its count and one card per object", () => {
    render(<Lanes label="Load plan" lanes={lanes} emptyLane="Nothing here" />);
    const blocked = screen.getByRole("listitem", { name: "Blocked" });
    expect(within(blocked).getAllByRole("article")).toHaveLength(2);
    expect(within(blocked).getByRole("heading", { level: 2 }).textContent).toContain("2");
    expect(within(screen.getByRole("listitem", { name: "Ready" })).getByText("Nothing here")).toBeTruthy();
  });
  it("shows the code with its text, the value band, facts and a secondary action", () => {
    const { container } = render(<Lanes label="Load plan" lanes={lanes} emptyLane="Nothing here" />);
    expect(screen.getByText("General data in customer master")).toBeTruthy();
    expect(container.querySelector("[data-band='critical']")?.textContent).toBe("62.0");
    expect(screen.getByText("3 blocking")).toBeTruthy();
    const action = screen.getByRole("link", { name: "Open the run" });
    expect(action.getAttribute("href")).toBe("/load/runs/1");
    expect(action.getAttribute("data-variant")).toBe("secondary");
    expect(screen.getByRole("link", { name: "Customer" }).getAttribute("href")).toBe("/o/x");
  });
  it("reads the share bar as text and hides it when every lane is empty", () => {
    const { unmount } = render(<Lanes label="Load plan" lanes={lanes} emptyLane="-" />);
    expect(screen.getByRole("img", { name: "Load plan: Blocked 2, Ready 0" })).toBeTruthy();
    unmount();
    render(<Lanes label="Load plan" lanes={[{ ...lanes[1] }]} emptyLane="-" />);
    expect(screen.queryByRole("img")).toBeNull();
  });
  it("turns the title into a toggle when the card picks on the page", () => {
    let picked = 0;
    render(<Lanes label="Rules" lanes={[{ id: "a", label: "High", tone: "watch", cards: [{ id: "r", title: "MM001, Weight blank", selected: true, onSelect: () => { picked++; } }] }]} emptyLane="-" />);
    const b = screen.getByRole("button", { name: "MM001, Weight blank" });
    expect(b.getAttribute("aria-pressed")).toBe("true");
    b.click();
    expect(picked).toBe(1);
  });
});
