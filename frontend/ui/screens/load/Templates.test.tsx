import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Templates } from "./Templates";

const sent = vi.hoisted(() => ({ check: [] as unknown[][], export: [] as unknown[][] }));
vi.mock("@/lib/api/v2/migration", async (orig) => {
  const real = await orig<Record<string, (...a: unknown[]) => unknown>>();
  return {
    ...real,
    checkTemplate: (...a: unknown[]) => { sent.check.push(a); return real.checkTemplate(...a); },
    exportTemplate: (...a: unknown[]) => { sent.export.push(a); return Promise.resolve("t.zip"); },
  };
});

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/load/templates?fixture=1");
});
afterEach(() => undo());

describe("Templates", () => {
  it("renders its title and real rows in fixture mode", async () => {
    renderScreen(<Templates />);
    expect(await screen.findByRole("heading", { level: 1, name: "Target templates" })).toBeTruthy();
    expect((await screen.findAllByRole("row")).length).toBeGreaterThan(0);
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("loads everything by default and prefills the since date with the last load", async () => {
    sent.check = []; sent.export = [];
    renderScreen(<Templates />);
    const check = await screen.findByRole("button", { name: "Check this template" });
    expect(screen.getByRole("radio", { name: "Everything" }).getAttribute("aria-checked")).toBe("true");
    fireEvent.click(screen.getByRole("radio", { name: "Only changes since" }));
    const since = (screen.getByLabelText("Changes since") as HTMLInputElement).value;
    expect(since).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(screen.getByText("Prefilled with the last load date.")).toBeTruthy();
    fireEvent.click(check);
    await waitFor(() => expect(sent.check.length).toBe(1));
    expect(sent.check[0][2]).toEqual({ load_mode: "incremental", since });
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    fireEvent.click(screen.getByLabelText(/Filled as CSV files/));
    fireEvent.click(screen.getByRole("button", { name: /^Export/ }));
    await waitFor(() => expect(sent.export.length).toBe(1));
    expect(sent.export[0][2]).toBe("csv");
    expect(sent.export[0][3]).toEqual({ load_mode: "incremental", since });
  });
});
