import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { Reports } from "./Reports";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());

const rowOf = (name: string) => within(screen.getByRole("group", { name: "Reports" })).getByText(name).closest("tr")!;
const recordRow = () => rowOf("Record fix sheet");

describe("Reports record fix sheet", () => {
  it("asks for a run, then a record, then offers Build", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><Reports /></ToastHost></AletheiaProvider>);
    await waitFor(() => expect(recordRow().textContent).toContain("Needs a run first"));
    const run = screen.getByRole("combobox", { name: "Run" }) as HTMLSelectElement;
    await waitFor(() => expect(run.options.length).toBeGreaterThan(1));
    fireEvent.change(run, { target: { value: run.options[1].value } });
    await waitFor(() => expect(recordRow().textContent).toContain("Needs a record"));
    fireEvent.change(screen.getByRole("textbox", { name: /^Record/ }), { target: { value: "100234" } });
    await waitFor(() => expect(within(recordRow()).getByRole("button", { name: "Build" })).toBeTruthy());
  });

  it("asks for an object for the object report and rule catalogue, then offers Build", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><Reports /></ToastHost></AletheiaProvider>);
    await waitFor(() => expect(rowOf("Rule catalogue").textContent).toContain("Needs an object"));
    const run = screen.getByRole("combobox", { name: "Run" }) as HTMLSelectElement;
    await waitFor(() => expect(run.options.length).toBeGreaterThan(1));
    fireEvent.change(run, { target: { value: run.options[1].value } });
    await waitFor(() => expect(rowOf("Object report").textContent).toContain("Needs an object"));
    const obj = screen.getByRole("combobox", { name: /^Object/ }) as HTMLSelectElement;
    await waitFor(() => expect(obj.options.length).toBeGreaterThan(1));
    expect(obj.options[1].textContent).toMatch(/^\S+ \S/);
    fireEvent.change(obj, { target: { value: obj.options[1].value } });
    await waitFor(() => expect(within(rowOf("Object report")).getByRole("button", { name: "Build" })).toBeTruthy());
    expect(within(rowOf("Rule catalogue")).getByRole("button", { name: "Build" })).toBeTruthy();
  });
});
