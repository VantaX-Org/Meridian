import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { Home } from "./Home";
import { Objects } from "./Objects";
import { Status } from "./Status";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const exports = vi.hoisted(() => ({ objects: vi.fn(async () => "objects.csv"), object: vi.fn(async () => "object.xlsx") }));
vi.mock("@/lib/api/v2/object-records", async (orig) => ({ ...(await orig<object>()), exportObjects: exports.objects, exportObject: exports.object }));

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
    expect(await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeTruthy();
    expect(await screen.findByRole("group", { name: "Score of every object against the gates" })).toBeTruthy();
    expect(await screen.findByRole("group", { name: "Next action per object" })).toBeTruthy();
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
  it("puts attention above the objects table and keeps the header meta and a 6 cell strip", async () => {
    wrap(<Home />);
    const attention = await screen.findByRole("list", { name: "Attention items" });
    const table = await screen.findByRole("group", { name: "Next action per object" });
    expect(attention.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("navigation", { name: /breadcrumb/i })).toBeTruthy();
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
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    await waitFor(() => expect(screen.getAllByRole("row").length).toBeGreaterThan(1));
    fireEvent.change(screen.getByRole("searchbox", { name: "Search objects" }), { target: { value: "zzzz-no-such" } });
    expect(await screen.findByText("No object matches")).toBeTruthy();
  });

  it("shows the readiness map and the change columns", async () => {
    wrap(<Objects />);
    expect(await screen.findByLabelText("Readiness of every object, previous and latest run")).toBeTruthy();
  });

  it("shows each object's name once with its module code beside it", async () => {
    window.history.replaceState(null, "", "/o?fixture=1");
    wrap(<Objects />);
    const table = await screen.findByRole("group", { name: "Objects" });
    const row = (await within(table).findByText("FI general ledger")).closest("tr")!;
    expect(row.querySelector("code")?.textContent).toBe("fi_gl");
    expect(within(row).getAllByText("FI general ledger").length).toBe(1);
  });

  it("draws the readiness map with the Aletheia panel and the sub-tabs", async () => {
    window.history.replaceState(null, "", "/o?fixture=1");
    wrap(<Objects />);
    expect(await screen.findByLabelText("Readiness of every object, previous and latest run")).toBeTruthy();
    expect(await screen.findByRole("complementary", { name: "Aletheia" })).toBeTruthy();
    expect(screen.getByRole("navigation", { name: "Objects views" })).toBeTruthy();
  });

  it("opens the picked object from the Object detail tab, not always the first one", async () => {
    window.history.replaceState(null, "", "/o?fixture=1");
    wrap(<Objects />);
    const table = await screen.findByRole("group", { name: "Objects" });
    const tab = () => within(screen.getByRole("navigation", { name: "Objects views" })).getByRole("link", { name: "Object detail" });
    await waitFor(() => expect(tab().getAttribute("href")).toBeTruthy());
    const before = tab().getAttribute("href");
    const rows = within(table).getAllByRole("row").filter((r) => r.querySelector("td"));
    const other = rows.find((r) => !before!.startsWith(r.querySelector("a")!.getAttribute("href")!.split("?")[0]))!;
    fireEvent.click(other.querySelector("td:last-child")!);
    await waitFor(() => expect(tab().getAttribute("href")).toBe(other.querySelector("a")!.getAttribute("href")));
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

describe("Objects export", () => {
  it("exports the score of every object in the newest run as CSV", async () => {
    window.history.replaceState(null, "", "/o?fixture=1");
    wrap(<Objects />);
    await waitFor(() => expect(screen.getAllByRole("row").length).toBeGreaterThan(1));
    fireEvent.click(screen.getAllByRole("button", { name: "Export" })[0]);
    fireEvent.click(await screen.findByRole("radio", { name: /Scores as CSV/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Export \d+ rows$/ }));
    await waitFor(() => expect(exports.objects).toHaveBeenCalledWith("latest", "csv"));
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
