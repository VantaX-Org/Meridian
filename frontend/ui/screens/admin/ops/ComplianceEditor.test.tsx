import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { getCompliance, type RetentionFamily } from "@/lib/api/v2/enterprise";
import { resetEnterpriseFixture } from "@/lib/api/v2/fixtures/enterprise";
import { ComplianceEditor } from "./ComplianceEditor";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const fail = vi.hoisted(() => ({ on: false }));
vi.mock("@/lib/api/v2/enterprise", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  return { ...m, putCompliance: (...a: unknown[]) => (fail.on ? Promise.reject(new Error("Server said no")) : (m.putCompliance as (...x: unknown[]) => unknown)(...a)) };
});

let undo: () => void = () => undefined;
beforeEach(() => { fail.on = false; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetEnterpriseFixture(); });
afterEach(() => undo());
const mount = (families: RetentionFamily[]) => renderWithQuery(<ToastHost><ComplianceEditor families={families} /></ToastHost>);
const longer = async () => {
  const families = (await getCompliance()).retention.families;
  const f = families.find((x) => x.configurable && x.days != null)!;
  mount(families);
  fireEvent.change(await screen.findByLabelText(new RegExp("^" + f.label)), { target: { value: String((f.days ?? 0) + 30) } });
};

describe("ComplianceEditor", () => {
  it("shows one field per data family", async () => {
    const families = (await getCompliance()).retention.families;
    mount(families);
    for (const f of families.filter((x) => x.configurable)) expect(await screen.findByLabelText(new RegExp("^" + f.label))).toBeTruthy();
  });

  it("has nothing to save with no families", () => {
    mount([]);
    const b = screen.getByRole("button", { name: "Save retention" });
    expect((b as HTMLButtonElement).disabled).toBe(true);
    expect(b.getAttribute("title")).toBe("Nothing to save");
  });

  it("shows the server error when the save fails", async () => {
    fail.on = true;
    await longer();
    fireEvent.click(screen.getByRole("button", { name: "Save retention" }));
    expect(await screen.findByText("Server said no")).toBeTruthy();
  });

  it("saves a longer period without asking", async () => {
    await longer();
    fireEvent.click(screen.getByRole("button", { name: "Save retention" }));
    expect(await screen.findByText("Retention saved")).toBeTruthy();
    expect(screen.queryByText("Keep data for a shorter time?")).toBeNull();
  });
});
