import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { getSystemOverrides } from "@/lib/api/v2/sys";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { bodyFrom, changed, OverridesCard, parsePairs } from "./OverridesCard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const SF = "a1b2c3d4-0003-4000-8000-000000000003";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s?fixture=1"); });
afterEach(() => undo());

describe("extract corrections", () => {
  it("parses KEY = value lines and keeps the broken ones as problems", () => {
    expect(parsePairs("A.B = C.d\n\n  E.F=G_*.h \nbroken")).toEqual({ map: { "A.B": "C.d", "E.F": "G_*.h" }, bad: ["broken"] });
    expect(bodyFrom({ sources: "", aliases: "Goal = Goal_4", excluded: "Photo\n\nX", locale: " ", pageSize: "500" }).body)
      .toEqual({ sources: {}, set_aliases: { Goal: "Goal_4" }, excluded_sets: ["Photo", "X"], locale: null, page_size: 500 });
    expect(changed({ locale: null, page_size: 1 }, { locale: "de_DE", page_size: 1 })).toBe("Label locale");
    expect(changed(null, { catalogue_cache: "cleared" })).toBe("Catalogue read again");
  });

  it("shows whether each correction is on the system and saves an edit with its history", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><OverridesCard id={SF} /></ToastHost></AletheiaProvider>);
    expect(await screen.findByText("Not on this system")).toBeTruthy();
    expect(screen.getByText("Found on this system")).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/^Label locale/), { target: { value: "de_DE" } });
    fireEvent.click(screen.getByRole("button", { name: "Save corrections" }));
    await waitFor(async () => expect((await getSystemOverrides(SF)).locale).toBe("de_DE"));
    const after = await getSystemOverrides(SF);
    expect(after.history).toHaveLength(1);
    expect(after.sources.map((e) => e.key)).toEqual(["EMPEMPLOYMENT.WORK_SCHEDULE"]);
  });

  it("refuses a source line without an equals sign", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><OverridesCard id={SF} /></ToastHost></AletheiaProvider>);
    fireEvent.change(await screen.findByLabelText(/^Sources/), { target: { value: "EMPJOB.X EmpJob.x" } });
    fireEvent.click(screen.getByRole("button", { name: "Save corrections" }));
    expect(await screen.findByText(/Not TABLE.FIELD = Entity.property/)).toBeTruthy();
    expect((await getSystemOverrides(SF)).history).toHaveLength(0);
  });
});
