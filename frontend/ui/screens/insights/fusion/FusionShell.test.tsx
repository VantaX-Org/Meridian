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
import { FusionHead, FusionNav, FusionPage, FxCard, FxExport } from "./FusionShell";

describe("FusionShell", () => {
  it("lists the three sections, each link with a tooltip", () => {
    render(<FusionNav />);
    const nav = screen.getByRole("navigation", { name: "Insights sections" });
    expect(nav.querySelectorAll("a")).toHaveLength(3);
    for (const a of Array.from(nav.querySelectorAll("a"))) expect(a.getAttribute("title")).toBeTruthy();
  });
  it("renders head, page and card", () => {
    render(<FusionPage><FusionHead eyebrow="Eye" title="Title" lead="Lead" /><FxCard title="Card" sub="Sub" action={<b>act</b>}>body</FxCard></FusionPage>);
    expect(screen.getByRole("heading", { level: 1, name: "Title" })).toBeTruthy();
    expect(screen.getByRole("region", { name: "Card" }).textContent).toContain("Sub");
  });
  it("FxExport shows only with two rows", () => {
    const cols = [{ key: "a", header: "A" }];
    const { rerender } = render(<FxExport id="x" title="X" columns={cols} rows={[{ a: 1 }]} />);
    expect(screen.queryByRole("button", { name: /Export view/ })).toBeNull();
    rerender(<FxExport id="x" title="X" columns={cols} rows={[{ a: 1 }, { a: 2 }]} />);
    expect(screen.getByRole("button", { name: /Export view/ })).toBeTruthy();
  });
});
