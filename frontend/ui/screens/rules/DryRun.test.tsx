import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { DryRun, customBody } from "./DryRun";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/rules/dry-run?fixture=1"); });
afterEach(() => undo());

describe("impact of a rule change", () => {
  it("waits for a rule id, then shows the records failing", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><DryRun /></ToastHost></AletheiaProvider>);
    const check = (await screen.findByRole("button", { name: "Check the impact" })) as HTMLButtonElement;
    expect(check.disabled).toBe(true);
    fireEvent.change(screen.getByRole("textbox", { name: /^Rule to change/ }), { target: { value: "MM142" } });
    expect(check.disabled).toBe(false);
    fireEvent.click(check);
    expect(await screen.findByText("Records failing")).toBeTruthy();
  });

  it("drafts a rule from words into the definition box", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><DryRun /></ToastHost></AletheiaProvider>);
    fireEvent.change(await screen.findByRole("textbox", { name: "What should the rule check?" }), { target: { value: "Every material has a base unit" } });
    fireEvent.click(screen.getByRole("button", { name: "Draft the rule" }));
    const box = screen.getByRole("textbox", { name: "Rule definition" }) as HTMLTextAreaElement;
    await vi.waitFor(() => expect(box.value).toContain("ZR000500"));
  });

  it("customBody turns the builder fields into the check the backend takes", () => {
    const d = { field: "MTART", condition: "domain_value_check", value: "ROH, FERT", severity: "high" as const };
    expect(customBody("material_master", d)).toMatchObject({ module: "material_master", check_class: "domain_value_check", field: "MTART", allowed_values: ["ROH", "FERT"], severity: "high" });
    expect(customBody("material_master", { ...d, condition: "regex_check", value: "^A" }).pattern).toBe("^A");
    expect(customBody("material_master", { ...d, condition: "null_check", value: "" })).not.toHaveProperty("allowed_values");
  });

  it("tries a built rule on the data and saves it", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><DryRun /></ToastHost></AletheiaProvider>);
    const field = (await screen.findByLabelText("Field")) as HTMLSelectElement;
    const run = field.closest("form")!.querySelector("button") as HTMLButtonElement;
    expect(run.textContent).toBe("Try it on the data");
    expect(run.disabled).toBe(true);
    await vi.waitFor(() => expect(field.options.length).toBeGreaterThan(1));
    fireEvent.change(field, { target: { value: field.options[1].value } });
    fireEvent.change(screen.getByLabelText("Condition"), { target: { value: "null_check" } });
    fireEvent.click(run);
    expect(await screen.findByText(/of 48.2K checked|of 48,210 checked/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save rule" }));
    expect(await screen.findByText(/^Rule CUS/)).toBeTruthy();
  });
});
