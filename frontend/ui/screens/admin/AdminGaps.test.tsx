import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { getTenantSettings } from "@/lib/api/v2/admin";
import { BundlePanel, DqsWeightsPanel } from "./access/SettingsPanels";
import { Audit } from "./ops/Audit";
import { Data } from "./ops/Data";
import { AdminBoard } from "./AdminBoard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const failing = vi.hoisted(() => ({ on: false }));
vi.mock("@/lib/v2/runs-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/runs-queries")>();
  return { ...m, useSystemsExtended: () => (failing.on ? { isLoading: false, isError: true, data: undefined, refetch: () => Promise.resolve() } : m.useSystemsExtended()) };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); failing.on = false; window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); resetRolesFixture(); });
afterEach(() => undo());

describe("admin gaps", () => {
  it("shows an error state with retry when systems fail to load", async () => {
    failing.on = true;
    renderWithQuery(<AletheiaProvider><AdminBoard /></AletheiaProvider>);
    expect(await screen.findByText("Systems did not load.")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Retry" }).length).toBeGreaterThan(0);
  });

  it("refuses DQS weights that do not add up to 100, then saves when they do", async () => {
    renderWithQuery(<ToastHost><DqsWeightsPanel saved={null} edit /></ToastHost>);
    expect(screen.getByTestId("dqs-sum").textContent).toContain("100");
    const box = screen.getByLabelText(/^Completeness/);
    fireEvent.change(box, { target: { value: "30" } });
    expect(screen.getByRole("alert").textContent).toContain("must add up to 100");
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/^Accuracy/), { target: { value: "20" } });
    const save = screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(async () => expect((await getTenantSettings()).dqs_weights?.completeness).toBe(30));
  });

  it("dry-runs a bundle, shows the changes per section, and applies after confirm", async () => {
    renderWithQuery(<ToastHost><BundlePanel edit /></ToastHost>);
    const input = document.querySelector("input[type=file]") as HTMLInputElement;
    const file = new File([JSON.stringify({ format: "meridian.tenant-config", version: 1, sections: {} })], "tenant.json", { type: "application/json" });
    fireEvent.change(input, { target: { files: [file] } });
    expect(await screen.findByText("3 to add, 2 to change, 15 unchanged, 3 kept.")).toBeTruthy();
    const table = screen.getByRole("group", { name: "Bundle changes" });
    expect(within(table).getByText(/^mappings$/i)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Apply bundle" }));
    expect(await screen.findByText("Apply this bundle?")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Apply bundle" }).at(-1)!);
    await waitFor(() => expect(screen.queryByText("3 to add, 2 to change, 15 unchanged, 3 kept.")).toBeNull());
  });

  it("refuses a file that is not JSON", async () => {
    renderWithQuery(<ToastHost><BundlePanel edit /></ToastHost>);
    const input = document.querySelector("input[type=file]") as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["not json"], "notes.txt")] } });
    expect(await screen.findByText("notes.txt is not a JSON file.")).toBeTruthy();
  });

  it("lists LLM calls under their own audit tab", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><Audit /></ToastHost></AletheiaProvider>);
    fireEvent.click(await screen.findByRole("tab", { name: "LLM calls" }));
    expect(await screen.findByRole("group", { name: "LLM calls" }, { timeout: 5000 })).toBeTruthy();
    expect(screen.getAllByText(/^remediation.agent$/i).length).toBeGreaterThan(0);
    expect(screen.getByText("Rule answered first")).toBeTruthy();
    expect(screen.getByText("Decisions by service")).toBeTruthy();
  });

  it("asks for the exact tenant name before a purge request and shows the token", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><Data /></ToastHost></AletheiaProvider>);
    const name = (await getTenantSettings()).name;
    const box = await screen.findByLabelText(/^Type the tenant name to continue/, undefined, { timeout: 5000 });
    const ask = screen.getByRole("button", { name: "Request purge" }) as HTMLButtonElement;
    fireEvent.change(box, { target: { value: name + "x" } });
    expect(ask.disabled).toBe(true);
    fireEvent.change(box, { target: { value: name } });
    expect(ask.disabled).toBe(false);
    fireEvent.click(ask);
    expect(await screen.findByText("Request a purge of all tenant data?")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Request purge" }).at(-1)!);
    expect(await screen.findByText(/Purge token purge-demo-token is issued/)).toBeTruthy();
  });
});
