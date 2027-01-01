import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderScreen } from "../test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Policy } from "./Policy";
import { route } from "./move-fixture";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/client", async (orig) => {
  const m = await orig<typeof import("@/lib/api/client")>();
  const mk = () => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() });
  return { ...m, default: mk(), uploadApiClient: mk() };
});

const EMPTY = { exclude_countries: [], active_status: [], decisions: [], not_in_source: [], source_wins_stages: [], jpb_labels: {}, first_record: {}, move_security: false, learning_licensed: false };
const out = (stored: boolean, policy = EMPTY) => ({ project: "alpha", stored, updated_by: null, updated_at: null, stages: ["Foundation", "Position"], policy });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); });
afterEach(() => undo());

describe("Policy", () => {
  it("says SAP standard applies when nothing is saved, and saves the edits", async () => {
    const calls = route({ "GET /api/v1/migration/move/policies/alpha": out(false), "PUT /api/v1/migration/move/policies/alpha": (b: unknown) => out(true, b as typeof EMPTY) });
    renderScreen(<Policy project="alpha" />);
    expect(await screen.findByText(/SAP standard applies/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/Excluded countries/), { target: { value: "QQA, QQB" } });
    fireEvent.click(screen.getByRole("switch", { name: /D2:/ }));
    fireEvent.click(screen.getByText("Foundation"));
    fireEvent.click(screen.getByRole("button", { name: "Save the policy" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("PUT"))).toBe(true));
    expect(calls.find((c) => c.key.startsWith("PUT"))?.body).toMatchObject({ exclude_countries: ["QQA", "QQB"], decisions: ["D2"], source_wins_stages: ["Foundation"] });
    expect(await screen.findByText("Saved. New plans take this policy.")).toBeTruthy();
  });
  it("keeps security data off until the project switches it on, and says what on means", async () => {
    const calls = route({ "GET /api/v1/migration/move/policies/alpha": out(true), "PUT /api/v1/migration/move/policies/alpha": (b: unknown) => out(true, b as typeof EMPTY) });
    renderScreen(<Policy project="alpha" />);
    const sw = await screen.findByRole("switch", { name: /Move security data/ });
    expect((sw as HTMLInputElement).checked).toBe(false);
    expect(screen.getByText(/Off, the default/)).toBeTruthy();
    fireEvent.click(sw);
    expect(screen.getByText(/Check every group and member before the live run/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save the policy" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("PUT"))).toBe(true));
    expect(calls.find((c) => c.key.startsWith("PUT"))?.body).toMatchObject({ move_security: true, learning_licensed: false });
  });
  it("shows the server reason when the save is refused", async () => {
    route({ "GET /api/v1/migration/move/policies/alpha": out(true), "PUT /api/v1/migration/move/policies/alpha": () => { throw Object.assign(new Error("422"), { response: { status: 422, data: { detail: "Unknown stage(s): Nope" } } }); } });
    renderScreen(<Policy project="alpha" />);
    fireEvent.click(await screen.findByRole("button", { name: "Save the policy" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Unknown stage(s): Nope");
  });
  it("offers a retry when the policy cannot be read", async () => {
    route({});
    renderScreen(<Policy project="alpha" />);
    expect(await screen.findByText(/could not be loaded/)).toBeTruthy();
  });
});
