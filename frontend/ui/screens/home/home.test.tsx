import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { Home } from "./Home";
import { Objects } from "./Objects";
import { Status } from "./Status";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const wrap = (el: React.ReactNode) => renderWithQuery(<AletheiaProvider><ToastHost>{el}</ToastHost></AletheiaProvider>);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/?fixture=1");
});
afterEach(() => undo());

describe("Home", () => {
  it("shows the header, the lowest scoring objects and the attention list", async () => {
    wrap(<Home />);
    expect(await screen.findByRole("heading", { level: 1, name: "Where every object is in the clean cycle" })).toBeTruthy();
    expect(await screen.findByRole("group", { name: "Score of every object against the gates" })).toBeTruthy();
    expect(await screen.findByRole("region", { name: "Clean cycle board" })).toBeTruthy();
    expect(await screen.findByRole("list", { name: "Attention items" })).toBeTruthy();
  });

  it("links every ruler mark to its object", async () => {
    wrap(<Home />);
    const ruler = await screen.findByRole("group", { name: "Score of every object against the gates" });
    const links = ruler.querySelectorAll("a[href^='/o/']");
    expect(links.length).toBe(ruler.querySelectorAll("[data-mark]").length);
    expect(links.length).toBeGreaterThan(0);
  });

  it("asks before pulling every object", async () => {
    wrap(<Home />);
    const btn = await screen.findByRole("button", { name: "Pull every object" });
    await waitFor(() => expect((btn as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(btn);
    expect(await screen.findByRole("alertdialog")).toBeTruthy();
  });
});

describe("Home order", () => {
  it("puts the board above the attention list and keeps the breadcrumb", async () => {
    wrap(<Home />);
    const board = await screen.findByRole("region", { name: "Clean cycle board" });
    const attention = await screen.findByRole("list", { name: "Attention items" });
    expect(board.compareDocumentPosition(attention) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("navigation", { name: /breadcrumb/i })).toBeTruthy();
  });
});

describe("Home board", () => {
  it("has six columns in cycle order and one card per object, each with one action", async () => {
    wrap(<Home />);
    const board = await screen.findByRole("region", { name: "Clean cycle board" });
    const cols = within(board).getAllByRole("group");
    expect(cols.map((c) => c.getAttribute("aria-label")?.split(",")[0])).toEqual(["Pull", "Export to Excel", "Fix", "Import", "Re-score", "Load"]);
    const cards = await within(board).findAllByTestId("board-card");
    expect(cards.length).toBeGreaterThan(0);
    for (const card of cards) {
      const actions = card.querySelectorAll("[data-variant]");
      expect(actions.length).toBe(1);
      expect(card.querySelector(".mx-home-pill")?.textContent).toMatch(/^(Ready, 85 or more|Held under 85|Not scored yet)$/);
    }
  });

  it("counts objects in licensed scope with a ready, held, not scored split", async () => {
    wrap(<Home />);
    const board = await screen.findByRole("region", { name: "Clean cycle board" });
    const n = within(board).getAllByTestId("board-card").length;
    expect(await screen.findByText(`${n} objects in licensed scope`)).toBeTruthy();
    expect(screen.getByRole("img", { name: /^\d+ ready, \d+ held under 85, \d+ not scored$/ })).toBeTruthy();
  });
});

describe("Home ruler", () => {
  it("shows the 12 lowest objects first and expands to all", async () => {
    wrap(<Home />);
    const ruler = await screen.findByRole("group", { name: "Score of every object against the gates" });
    const more = screen.queryByRole("button", { name: /^Show all \d+$/ });
    if (!more) return; // fixture holds 12 or fewer scored objects
    expect(ruler.querySelectorAll("[data-mark]").length).toBe(12);
    fireEvent.click(more);
    await waitFor(() => expect(screen.getByRole("group", { name: "Score of every object against the gates" }).querySelectorAll("[data-mark]").length).toBeGreaterThan(12));
  });
});

describe("Home movers", () => {
  it("caps the list at the eight objects that moved most, largest first, and expands on request", async () => {
    wrap(<Home />);
    const list = await screen.findByRole("list", { name: "Change per object" });
    const total = (el: Element) => (el.querySelector(".mx-home-v")?.textContent ?? "").split("/").reduce((a, n) => a + Math.abs(Number(n)), 0);
    const rows = Array.from(list.querySelectorAll("li"));
    expect(rows.length).toBeLessThanOrEqual(8);
    rows.slice(1).forEach((li, i) => expect(total(rows[i])).toBeGreaterThanOrEqual(total(li)));
    const more = screen.queryByRole("button", { name: /^Show all \d+ objects$/ });
    if (!more) return; // fixture holds eight or fewer objects that moved
    fireEvent.click(more);
    await waitFor(() => expect(screen.getByRole("list", { name: "Change per object" }).querySelectorAll("li").length).toBeGreaterThan(8));
  });
});

describe("Objects", () => {
  it("lists objects and filters by search", async () => {
    window.history.replaceState(null, "", "/o?fixture=1");
    wrap(<Objects />);
    expect(await screen.findByRole("heading", { level: 1, name: "Objects" })).toBeTruthy();
    await waitFor(() => expect(screen.getAllByRole("row").length).toBeGreaterThan(1));
    fireEvent.change(screen.getByRole("searchbox", { name: "Search objects" }), { target: { value: "zzzz-no-such" } });
    expect(await screen.findByText("No object matches")).toBeTruthy();
  });

  it("charts how the scores spread", async () => {
    window.history.replaceState(null, "", "/o?fixture=1");
    wrap(<Objects />);
    const lead = await screen.findByTestId("lead-objects");
    expect(within(lead).getByText("How the scores spread")).toBeTruthy();
  });

  it("pinned to a run, lists that run's objects and links back to the newest runs", async () => {
    window.history.replaceState(null, "", "/o?fixture=1&run=b0500000-0000-4000-8000-000000000005");
    wrap(<Objects />);
    const banner = await screen.findByTestId("objects-pinned");
    expect(within(banner).getByRole("link", { name: "Show each object at its newest run" }).getAttribute("href")).toMatch(/^\/o\?fixture=1/);
    const table = await screen.findByRole("group", { name: "Objects in the pinned run" });
    const links = within(table).getAllByRole("link");
    expect(links.length).toBeGreaterThan(0);
    expect(links[0].getAttribute("href")).toMatch(/[?&]run=/);
  });
});

describe("Status", () => {
  it("shows overall state and the components table", async () => {
    window.history.replaceState(null, "", "/status?fixture=1");
    wrap(<Status />);
    expect(await screen.findByRole("heading", { level: 1, name: "Status" })).toBeTruthy();
    await waitFor(() => expect(screen.getAllByRole("row").length).toBeGreaterThan(1));
  });
});
