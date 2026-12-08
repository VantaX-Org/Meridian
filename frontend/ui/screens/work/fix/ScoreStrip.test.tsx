import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import type { WorkRow } from "@/lib/api/v2/types";
import { heldText, noGainText, ScoreStrip } from "./ScoreStrip";

const m = vi.hoisted(() => ({ simulateFix: vi.fn() }));
vi.mock("@/lib/api/v2/step9", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/step9")>()), simulateFix: m.simulateFix }));

beforeEach(() => { window.history.replaceState(null, "", "/work"); });
afterEach(() => vi.clearAllMocks());

const draft = (k: string) => ({ module: "material_master", record_key: k, checks: ["MM142"], status: "proposed" }) as unknown as WorkRow;
const state = (score: number, cap: number | null) => ({ score, raw_score: score, cap_level: cap, breaches: cap === null ? [] : ["MM142"] });

describe("ScoreStrip", () => {
  it("asks for one object first and blocks the load file with nothing drafted", () => {
    renderWithQuery(<ScoreStrip module={null} drafts={[]} fullRules={[]} onCreate={() => undefined} />);
    expect(screen.getByText("Pick one object to see the projected score")).toBeTruthy();
    expect(screen.getByTestId("projected").textContent).toBe("No fixes drafted");
    const b = screen.getByTestId("create-load-file") as HTMLButtonElement;
    expect(b.disabled).toBe(true);
    expect(m.simulateFix).not.toHaveBeenCalled();
  });

  it("shows the projected score of the drafted fixes and opens the load file", async () => {
    m.simulateFix.mockResolvedValue({ before: state(68, 70), after: state(88, null) });
    const onCreate = vi.fn();
    renderWithQuery(<ScoreStrip module="material_master" drafts={[draft("A"), draft("B")]} fullRules={[]} onCreate={onCreate} />);
    await waitFor(() => expect(screen.getByTestId("projected").textContent).toBe("88"));
    expect(m.simulateFix).toHaveBeenCalledWith({ module: "material_master", records: [{ module: "material_master", record_key: "A" }, { module: "material_master", record_key: "B" }] });
    expect(screen.getByTestId("held-note").textContent).toContain("Held at the 70 gate");
    expect(screen.getByTestId("decision-sentence").textContent).toBe("2 draft decisions in 1 rule");
    fireEvent.click(screen.getByTestId("create-load-file"));
    expect(onCreate).toHaveBeenCalled();
  });

  it("keeps quiet about the projection when the simulation fails", async () => {
    m.simulateFix.mockRejectedValue(new Error("down"));
    renderWithQuery(<ScoreStrip module="material_master" drafts={[draft("A")]} fullRules={[]} onCreate={() => undefined} />);
    await waitFor(() => expect(m.simulateFix).toHaveBeenCalled());
    expect(screen.getByTestId("projected").textContent).toBe("Not scored yet");
  });

  it("explains a held cap and a score that does not move", () => {
    expect(heldText({ cap_level: null, breaches: [] }, null)).toBeNull();
    expect(heldText({ cap_level: 70, breaches: ["A"] }, { cap_level: null })?.body).toContain("The drafted fixes lift the cap");
    expect(noGainText(state(70, 70), state(70, 70))).toBe("The drafted fixes leave the 70 gate in place, so the shown score stays at 70.");
    expect(noGainText(state(70, null), state(80, null))).toBeNull();
  });
});
