import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as rulelib from "@/lib/api/v2/rulelib";
import { InsightsScreen } from "../insights/InsightsScreen";
import { WhereFrom } from "./WhereFrom";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const RUN = "d3229ded-0708-4967-9dfb-1b7f4fada953";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/work?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

describe("where this came from", () => {
  it("lists user, transaction and dates, with counts by user and by transaction", async () => {
    renderWithQuery(<WhereFrom versionId={RUN} checkId="MM003" />);
    const origins = within(await screen.findByRole("group", { name: "Origins of the failing values" }));
    expect(origins.getByText("DEMO_STEWARD")).toBeTruthy();
    expect(origins.getByText("MM02")).toBeTruthy();
    expect(origins.getByText("Entered by hand")).toBeTruthy();
    expect(origins.getByText(/ to /)).toBeTruthy();
    expect(within(screen.getByRole("group", { name: "Failing values by user" })).getByText("RFC_INTERFACE")).toBeTruthy();
    expect(within(screen.getByRole("group", { name: "Failing values by transaction" })).getByText("LSMW")).toBeTruthy();
  });

  it("says when the origin is not traced yet", async () => {
    renderWithQuery(<WhereFrom versionId={RUN} checkId="NO-SUCH-RULE" />);
    expect(await screen.findByText("No origin yet")).toBeTruthy();
  });

  it("drafts a critical rule version to stop it at source", async () => {
    const spy = vi.spyOn(rulelib, "createRuleVersion");
    renderWithQuery(<ToastHost><WhereFrom versionId={RUN} checkId="MM003" /></ToastHost>);
    fireEvent.click(await screen.findByRole("button", { name: "Stop it at source" }));
    const note = screen.getByLabelText("Note") as HTMLTextAreaElement;
    expect(note.value).toMatch(/^Block at entry: 60% of the failing values were last set by RFC_INTERFACE/);
    fireEvent.click(screen.getByRole("button", { name: "Save as a draft" }));
    await waitFor(() => expect(spy).toHaveBeenCalledWith("MM003", { severity: "critical" }, note.value));
  });

  it("holds the save for a role that cannot manage rules", async () => {
    window.history.replaceState(null, "", "/work?fixture=1&role=viewer");
    renderWithQuery(<WhereFrom versionId={RUN} checkId="MM003" />);
    fireEvent.click(await screen.findByRole("button", { name: "Stop it at source" }));
    expect((screen.getByRole("button", { name: "Save as a draft" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("opens from a root cause cluster on Insights", async () => {
    window.history.replaceState(null, "", "/insights?fixture=1");
    renderWithQuery(<AletheiaProvider><InsightsScreen /></AletheiaProvider>);
    fireEvent.click(await screen.findByRole("tab", { name: "Root causes" }));
    fireEvent.click(await screen.findByRole("button", { name: "Where from" }));
    expect(await screen.findByRole("group", { name: "Origins of the failing values" })).toBeTruthy();
  });
});
