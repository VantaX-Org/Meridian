import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { CompareRecordsCard } from "./CompareRecordsCard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/run/a/vs/b?fixture=1"); });
afterEach(() => undo());

const V2 = "d3229ded-0708-4967-9dfb-1b7f4fada953";
const V1 = "b0500000-0000-4000-8000-000000000005";

describe("CompareRecordsCard", () => {
  it("shows totals and per-rule changes, and drills into the record keys", async () => {
    renderWithQuery(<CompareRecordsCard v2={V2} v1={V1} />);
    const table = await screen.findByRole("group", { name: "Record changes by rule" });
    expect(screen.getAllByText("Newly failing").length).toBeGreaterThan(0);
    const open = within(table).getAllByRole("button", { name: "Show records" });
    expect(open[0].getAttribute("title")).toMatch(/^List the record keys of /);
    fireEvent.click(open[0]);
    const keys = await screen.findByRole("group", { name: /^Record keys of / });
    expect(within(keys).getAllByRole("row").length).toBeGreaterThan(1);
    const prev = screen.getByRole("button", { name: "Previous" }) as HTMLButtonElement;
    expect(prev.disabled).toBe(true);
    expect(prev.getAttribute("title")).toBe("Show the previous 50 records");
  });
});
