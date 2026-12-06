import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import AletheiaPanel from "@/ui/kit/AletheiaPanel";
import { AletheiaProvider, ToastHost, useAletheia } from "@/ui/kit";
/** Stands in for the shell dock launcher, which owns Ask Aletheia. */
const Dock = () => { const chat = useAletheia(); return <button type="button" onClick={() => chat.setOpen(true)}>Open dock</button>; };
import { Rules } from "./Rules";
import { Rule } from "./Rule";
import { DryRun } from "./DryRun";
import { BUCKET_TONE, Promotion } from "./Promotion";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const labels = { title: "Aletheia", scope: "All objects", close: "Close", inputLabel: "Ask a question", send: "Send", evidence: "Evidence", suggestionsLabel: "Suggested questions", threadLabel: "Conversation" };
const withChat = (ui: React.ReactNode) => (
  <AletheiaProvider>
    {ui}
    <Dock />
    <AletheiaPanel labels={labels} />
  </AletheiaProvider>
);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/rules?fixture=1");
});
afterEach(() => undo());

describe("rules screens", () => {
  it("the library lists rules and has the author, promotion and scoring links", async () => {
    renderWithQuery(withChat(<Rules />));
    expect(await screen.findByRole("heading", { level: 1, name: "Rules" })).toBeTruthy();
    await waitFor(() => expect(within(screen.getByRole("grid")).getAllByRole("row").length).toBeGreaterThan(1));
    expect(screen.getByRole("link", { name: "Rule promotion" }).getAttribute("href")).toContain("/rules/promotion");
    expect(screen.getByRole("button", { name: "More" })).toBeTruthy();
  });

  it("opens the Aletheia chat scoped to the library", async () => {
    renderWithQuery(withChat(<Rules />));
    await screen.findByRole("heading", { level: 1, name: "Rules" });
    expect(screen.queryByRole("button", { name: "Ask Aletheia" })).toBeNull();
    await waitFor(() => { fireEvent.click(screen.getByRole("button", { name: "Open dock" })); expect(screen.getByRole("dialog")).toBeTruthy(); });
  });

  it("a rule page shows its tabs and the fix tab offers suppress", async () => {
    renderWithQuery(withChat(<Rule id="MM142" />));
    expect(await screen.findByRole("tab", { name: "Overview" })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Fix" }));
    expect(await screen.findByRole("button", { name: "Suppress the rule" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Try a change" }).getAttribute("href")).toContain("/rules/dry-run?rule=MM142");
  });

  it("a rule page leads with the board: tiles, chart, breakdowns, records and bulk actions", async () => {
    renderWithQuery(withChat(<Rule id="MM142" />));
    expect(await screen.findByRole("link", { name: "Open in clean cycle" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open in clean cycle" }).getAttribute("href")).toContain("/work?");
    expect(screen.getByText("Records failing in this run")).toBeTruthy();
    expect(screen.getByText("Pass rate")).toBeTruthy();
    expect(screen.getByText("Value at risk")).toBeTruthy();
    expect(screen.getByText("Proposed fixes ready for auto-cleanse")).toBeTruthy();
    expect(screen.getByText("S/4HANA features blocked until it passes")).toBeTruthy();
    expect(screen.getByText("What the rule checks")).toBeTruthy();
    expect(screen.getByText("Where it fails")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Apply all" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add to workbook" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Assign" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Apply 0 fixes" })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: /Records/ })).toBeNull();
  });

  it("the dry run page renders its form", async () => {
    renderWithQuery(withChat(<DryRun />));
    expect(await screen.findByRole("heading", { level: 1, name: "Try a rule change" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Go to promotion" })).toBeTruthy();
  });

  it("tones every promotion verdict through the status vocabulary", () => {
    expect(BUCKET_TONE).toEqual({ promote: "go", review: "watch", skip_unused: "neutral", needs_value_set: "watch" });
  });

  it("the promotion page lists objects with generated rules", async () => {
    renderWithQuery(withChat(<Promotion />));
    expect(await screen.findByRole("heading", { level: 1, name: "Rule promotion" })).toBeTruthy();
  });

  it("the promotion page edits the thresholds with the defaults beside them", async () => {
    renderWithQuery(<ToastHost>{withChat(<Promotion />)}</ToastHost>);
    const box = await screen.findByTestId("promotion-thresholds", undefined, { timeout: 5000 });
    const input = within(box).getByLabelText(/Highest failure rate/) as HTMLInputElement;
    expect(within(box).getAllByText(/^Default /).length).toBe(4);
    const save = within(box).getByRole("button", { name: "Save thresholds" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(input, { target: { value: "2" } });
    expect(within(box).getByText("Out of range")).toBeTruthy();
    expect(save.disabled).toBe(true);
    fireEvent.change(input, { target: { value: "0.2" } });
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    expect(await screen.findByText("Thresholds saved")).toBeTruthy();
  });
});

describe("draft rules", () => {
  it("tries a draft on the data and publishes it", async () => {
    window.history.replaceState(null, "", "/rules?view=drafts&fixture=1");
    renderWithQuery(withChat(<ToastHost><Rules /></ToastHost>));
    const list = await screen.findByRole("group", { name: "Draft rules" }, { timeout: 5000 });
    const row = (await within(list).findAllByRole("row"))[1];
    fireEvent.click(within(row).getByRole("button", { name: "Try it on the data" }));
    expect(await within(list).findByText(/of .* records fail$/)).toBeTruthy();
    fireEvent.click(within(row).getByRole("button", { name: "Publish" }));
    expect(await screen.findByText("Rule published")).toBeTruthy();
  });
});
