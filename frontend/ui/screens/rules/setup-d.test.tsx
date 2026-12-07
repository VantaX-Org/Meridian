import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { CoverageMatrixCard, HitHistoryCard } from "./RulesViews";
import { DdicPicker } from "./DdicPicker";
import { PackEvidence } from "./PackEvidence";
import { MentionsBadge } from "@/ui/shell/global";
import { Digests } from "@/ui/screens/people/Digests";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/rules?fixture=1"); });
afterEach(() => undo());

const wrap = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);

describe("rule coverage matrix", () => {
  it("shows rules per object and DAMA dimension with totals", async () => {
    wrap(<CoverageMatrixCard />);
    expect(await screen.findByText("Thin cells")).toBeTruthy();
    expect(screen.getAllByRole("row").length).toBeGreaterThan(1);
  });
});

describe("hit rate history", () => {
  it("reads the history of one object with a run and object picker", async () => {
    wrap(<HitHistoryCard modules={["material_master"]} />);
    expect(await screen.findByLabelText("From run")).toBeTruthy();
    expect(screen.getByLabelText("Object")).toBeTruthy();
  });
});

describe("dictionary picker", () => {
  it("looks a field up and hands it to the rule builder", async () => {
    const onPick = vi.fn();
    wrap(<DdicPicker suggestion="MARA.MTART" onPick={onPick} />);
    fireEvent.click(screen.getByRole("button", { name: "Look up" }));
    const use = await screen.findByRole("button", { name: "Use this field" });
    expect(use.getAttribute("title")).toContain("MARA.MTART");
    fireEvent.click(use);
    expect(onPick).toHaveBeenCalledWith("MTART", expect.any(String));
  });
});

describe("policy pack evidence", () => {
  it("opens the evidence with a run picker", async () => {
    wrap(<PackEvidence packId="popia" name="POPIA" />);
    fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));
    expect(await screen.findByLabelText("Evidence as of")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Hide evidence" }).getAttribute("title")).toBeTruthy();
  });
});

describe("mentions badge", () => {
  it("links to the inbox with the unread count in its label", async () => {
    wrap(<MentionsBadge />);
    const a = await screen.findByTestId("mentions");
    expect(a.getAttribute("href")).toContain("/me/notifications");
    await waitFor(() => expect(a.getAttribute("title")).toMatch(/unread mentions/));
  });
});

describe("owner digests", () => {
  it("asks before mailing and says it sends mail", async () => {
    window.history.replaceState(null, "", "/people?fixture=1");
    wrap(<Digests />);
    const btn = await screen.findByRole("button", { name: "Send owner digests" });
    expect(btn.getAttribute("title")).toBeTruthy();
    fireEvent.click(btn);
    expect(await screen.findByText(/This sends mail now/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Send mail" })).toBeTruthy();
  });

  it("offers the roles from the role matrix in the digest form", async () => {
    window.history.replaceState(null, "", "/people?fixture=1");
    wrap(<Digests />);
    fireEvent.click(await screen.findByRole("button", { name: "New digest" }));
    await waitFor(() => expect([...screen.getByLabelText("Role").querySelectorAll("option")].some((o) => o.value === "data_steward")).toBe(true));
  });
});
