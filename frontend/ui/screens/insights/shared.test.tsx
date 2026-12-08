import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/insights?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);

import { render } from "@testing-library/react";
import { Gate, InsightsNav, Mod, Tbl, day, money, n0, n1, pc, sevLabel, sevOf } from "./shared";

describe("insight formatters", () => {
  it("print n/a for missing numbers", () => {
    expect([n0(null), n1(undefined), pc(null), money(null), day(null)]).toEqual(Array(5).fill("n/a"));
    expect(n0(1234.4)).toMatch(/1.?234/);
    expect(n1(2.25)).toMatch(/2[.,][23]/);
    expect(money(1500, "ZAR")).toMatch(/^ZAR 1[.,]5K?/);
  });
  it("falls back to info for an unknown severity", () => {
    expect(sevOf("bogus")).toBe("info");
    expect(sevLabel("critical")).toBe("Critical");
    expect(sevLabel(null)).toBe("Info");
  });
});

describe("insight building blocks", () => {
  it("Gate shows the error with a retry, the empty state, then the children", () => {
    const refetch = vi.fn();
    const { rerender } = render(<Gate q={{ isLoading: false, isError: true, refetch }} empty={false} emptyHeading="Nothing">x</Gate>);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
    rerender(<Gate q={{ isLoading: false, isError: false, refetch }} empty emptyHeading="Nothing">x</Gate>);
    expect(screen.getByText("Nothing")).toBeTruthy();
    rerender(<Gate q={{ isLoading: false, isError: false, refetch }} empty={false} emptyHeading="Nothing">child</Gate>);
    expect(screen.getByText("child")).toBeTruthy();
  });
  it("Tbl marks the active row and offers an export only with two rows", () => {
    const cols = [{ key: "a", label: "Name", render: (r: { id: string }) => r.id }];
    const { rerender } = render(<Tbl id="t" label="T" cols={cols} rows={[{ id: "one" }]} rowKey={(r) => r.id} />);
    expect(screen.queryByRole("button", { name: /Export view/ })).toBeNull();
    rerender(<Tbl id="t" label="T" cols={cols} rows={[{ id: "one" }, { id: "two" }]} rowKey={(r) => r.id} active="two" />);
    expect(screen.getByRole("button", { name: /Export view/ })).toBeTruthy();
    expect(screen.getByText("two").closest("tr")?.getAttribute("aria-current")).toBe("true");
  });
  it("Mod keeps the code beside its text", () => {
    render(<Mod code="material_master" />);
    expect(screen.getByText("Material master")).toBeTruthy();
  });
  it("InsightsNav marks the current screen", () => {
    render(<InsightsNav here="value" />);
    expect(screen.getByRole("link", { name: "Value" }).getAttribute("aria-current")).toBe("page");
  });
});
