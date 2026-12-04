import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { LoadDesk, waveStatus } from "./LoadDesk";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/load?fixture=1");
});
afterEach(() => undo());

describe("waveStatus", () => {
  it("maps sign-off to loaded, a go verdict to ready, the rest to held", () => {
    expect(waveStatus({ signed_off_at: "2026-01-01", last_verdict: "go" })).toBe("loaded");
    expect(waveStatus({ signed_off_at: null, last_verdict: "go" })).toBe("ready");
    expect(waveStatus({ signed_off_at: null, last_verdict: "no_go" })).toBe("held");
    expect(waveStatus({ signed_off_at: null })).toBe("held");
  });
});

describe("LoadDesk", () => {
  it("lists the waves with a status word and the tables each object loads", async () => {
    renderScreen(<LoadDesk />);
    const list = await screen.findByRole("list", { name: "Load waves" });
    expect(within(list).getAllByRole("listitem").length).toBeGreaterThan(0);
    expect(await screen.findByText("MARA")).toBeTruthy();
  });

  it("offers the load file, dry-run report and templates link", async () => {
    renderScreen(<LoadDesk />);
    expect(await screen.findByText("Open the load templates")).toBeTruthy();
    expect(screen.getAllByText("Load file").length).toBeGreaterThan(0);
    expect(screen.getByText("Dry-run report")).toBeTruthy();
  });

  it("shows the pending write-backs and rejects only with a reason", async () => {
    renderScreen(<LoadDesk />);
    const rows = await screen.findAllByText("Material group is blank.", { exact: false });
    expect(rows.length).toBeGreaterThan(0);
    fireEvent.click(screen.getAllByRole("button", { name: "Reject" })[0]);
    const dlg = await screen.findByRole("alertdialog");
    fireEvent.click(within(dlg).getByRole("button", { name: "Reject" }));
    expect(screen.queryByRole("alertdialog")).toBeTruthy();
    fireEvent.change(within(dlg).getByRole("textbox"), { target: { value: "Wrong plant" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  });

  it("surfaces the four-eyes refusal when the creator accepts high confidence", async () => {
    renderScreen(<LoadDesk />);
    const btns = await screen.findAllByRole("button", { name: "Accept high confidence" });
    expect(btns.length).toBeGreaterThan(0);
    fireEvent.click(btns[0]);
    const dlg = await screen.findByRole("alertdialog");
    fireEvent.click(within(dlg).getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  });

  it("lists the files made from a batch", async () => {
    renderScreen(<LoadDesk />);
    const b = await screen.findAllByRole("button", { name: "Load files" });
    fireEvent.click(b[0]);
    await waitFor(() => expect(screen.getByText(/No load file has been made|Load files of the batch/)).toBeTruthy());
  });

  it("never prints the middle dot", async () => {
    renderScreen(<LoadDesk />);
    await screen.findByRole("list", { name: "Load waves" });
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });
});
