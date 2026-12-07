import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { resetFindingsFixture } from "@/lib/api/v2/fixtures/findings";
import { FindingsBoard } from "./FindingsBoard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const setValue = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/v2/work", async (orig) => {
  const a = await orig<typeof import("@/lib/api/v2/work")>();
  setValue.mockImplementation(a.postSetValue);
  return { ...a, postSetValue: setValue };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); resetFindingsFixture(); window.history.replaceState(null, "", "/work/findings?fixture=1"); });
afterEach(() => undo());

describe("FindingsBoard", () => {
  it("lists failing rules, opens a group and asks before accepting all", async () => {
    renderWithQuery(<AletheiaProvider><FindingsBoard /></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1, name: "Findings" })).toBeTruthy();
    const table = await screen.findByRole("group", { name: "Findings" });
    await waitFor(() => expect(table.querySelectorAll("tbody tr").length).toBeGreaterThan(0));
    fireEvent.click(table.querySelectorAll("tbody tr")[0] as HTMLElement);
    fireEvent.click(await screen.findByRole("button", { name: /^Accept all \d+$/ }));
    expect(await screen.findByText(/^Accept \d+ proposed fixes\?$/)).toBeTruthy();
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("prefills the group value with Meridian's suggestion, names its basis and saves an edit", async () => {
    renderWithQuery(<AletheiaProvider><FindingsBoard /></AletheiaProvider>);
    const table = await screen.findByRole("group", { name: "Findings" });
    await waitFor(() => expect(table.querySelectorAll("tbody tr").length).toBeGreaterThan(0));
    const rows = Array.from(table.querySelectorAll("tbody tr")) as HTMLElement[];
    const row = rows.find((r) => (r.textContent ?? "").includes("MM142"));
    expect(row).toBeTruthy();
    fireEvent.click(row as HTMLElement);
    const box = (await screen.findByTestId("group-value")) as HTMLInputElement;
    expect(box.value).toBe("EA");
    expect(await screen.findByText(/^Suggested by Meridian from the rule for \d+% of these records$/)).toBeTruthy();
    const set = screen.getByTestId("group-set");
    expect(set.textContent).toBe("Accept suggestion");
    expect(set.getAttribute("title")).toBe("Use Meridian's suggested value for every blank record of this rule");
    fireEvent.change(box, { target: { value: "PC" } });
    expect(set.textContent).toBe("Save value");
    fireEvent.click(screen.getByRole("button", { name: "Reset to suggestion" }));
    expect(box.value).toBe("EA");
    fireEvent.change(box, { target: { value: "" } });
    expect(set.hasAttribute("disabled")).toBe(true);
    expect(set.getAttribute("title")).toBe("Type a value to save it.");
    fireEvent.change(box, { target: { value: "PC" } });
    fireEvent.click(set);
    fireEvent.click(await screen.findByRole("button", { name: "Apply" }));
    await waitFor(() => expect(setValue).toHaveBeenCalledWith("MM142", "PC", true, expect.anything()));
  });
});
