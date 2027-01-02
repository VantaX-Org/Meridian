import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { FactGraphCards } from "./Engine";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const can = vi.hoisted(() => ({ allow: true }));
vi.mock("@/ui/screens/admin/common", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));

let undo: () => void = () => undefined;
beforeEach(() => { can.allow = true; undo = stubLayout(); window.history.replaceState(null, "", "/admin/engine?fixture=1"); });
afterEach(() => undo());

const mount = () => renderWithQuery(<ToastHost><FactGraphCards /></ToastHost>);

describe("FactGraphCards", () => {
  it("shows records sent, standing answers, answers at risk and terms to teach", async () => {
    mount();
    await screen.findByText("tax number"); expect(screen.getByText(/^48\D?210$/)).toBeTruthy();
    expect(screen.getByText("Business partner")).toBeTruthy();
    expect((await screen.findAllByText("Which plant holds most material_master records?")).length).toBeGreaterThan(0);
    expect(screen.getByText("Withdrawn")).toBeTruthy();
    expect(screen.getByText("tax number")).toBeTruthy();
  });

  it("answers a question with the facts it rests on", async () => {
    mount();
    fireEvent.change(await screen.findByLabelText("Question"), { target: { value: "material type" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText(/2,904 material_master records have no material type/)).toBeTruthy();
    expect(screen.getByText(/Confidence 91%, coverage 86%\. Answers of this kind were right 18 of 20 times/)).toBeTruthy();
    expect(screen.getByText("material_master:run v-12")).toBeTruthy();
  });

  it("shows the engine's record: its ledger and what it took back", async () => {
    mount();
    expect(await screen.findByText(/128 ledger entries, head 9f2c4a1be07d3c55\. Checked again 6 times\./)).toBeTruthy();
    expect(screen.getByRole("heading", { name: "The engine's record" })).toBeTruthy();
    expect(screen.getAllByText("Plant 1000 (61%)").length).toBeGreaterThan(0);
  });

  it("hides the teach form without manage_rules", async () => {
    can.allow = false;
    mount();
    await screen.findByText("tax number");
    expect(screen.queryByRole("button", { name: "Teach" })).toBeNull();
  });
});
