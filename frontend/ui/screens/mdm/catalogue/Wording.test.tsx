import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { StandardsView, UnitsView, WordsView } from "./Wording";

const m = vi.hoisted(() => ({ sys: vi.fn(), terms: vi.fn(), decide: vi.fn(), tpls: vi.fn(), trans: vi.fn(), units: vi.fn(), prev: vi.fn(), save: vi.fn(), propose: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/runs", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/runs")>()), getSystemsExtended: m.sys }));
vi.mock("@/lib/api/v2/normalisation", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/normalisation")>()),
  getTerms: m.terms, decideTerms: m.decide, getTemplates: m.tpls, transitionTemplate: m.trans, getUnits: m.units, previewTemplate: m.prev, saveTemplate: m.save, proposeTerm: m.propose,
}));

const term = (id: string, o: Record<string, unknown> = {}) => ({ id, kind: "synonym", language: "E", material_type: "", term: `word-${id}`, preferred: `std-${id}`, status: "proposed", origin: "learned", support: 5, against: 1, conflict: false, impact_n: 12, proposed_by_label: "system", decided_by_label: null, decided_at: null, ...o });
const tpl = (o: Record<string, unknown> = {}) => ({ id: "t1", name: "Raw material standard", material_type: "ROH", material_group: null, language: "E", version: 1, state: "draft", body: { parts: [{ part: "noun", source: "token", required: true }], separator: " ", case: "upper", abbreviate: true, max_len: 40 }, note: null, created_by_label: "Demo steward", ...o });

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/?fixture=1");
  m.sys.mockResolvedValue([{ id: "s1", name: "Demo ECC", system_type: "sap" }]);
  m.terms.mockResolvedValue({ items: [term("a"), term("b", { status: "active", conflict: true })], next: null, proposed: 1 });
  m.tpls.mockResolvedValue({ items: [tpl(), tpl({ id: "t2", name: "Active one", state: "active", created_by_label: "Other" })] });
  m.units.mockResolvedValue({ source: "system", units: [{ code: "KG", text: "Kilogram", dimension: "MASS" }], dimensions: [{ dimension: "MASS", role: "mass", units: 1 }], languages: ["E"], synonyms: [term("u1", { kind: "unit", term: "kilo", preferred: "KG", status: "active" })] });
  m.prev.mockResolvedValue({ items: [], conforming: 0, total_sampled: 0 });
  m.decide.mockResolvedValue({ updated: 1, skipped: [] }); m.trans.mockResolvedValue(tpl()); m.save.mockResolvedValue(tpl()); m.propose.mockResolvedValue(term("n"));
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = (ui: React.ReactElement) => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close">{ui}</SheetHost></ToastHost></AletheiaProvider>);

describe("WordsView", () => {
  it("loads, then lists words with support and impact", async () => {
    m.terms.mockReturnValueOnce(new Promise(() => undefined));
    const a = mount(<WordsView />);
    expect(screen.getByRole("status", { name: "Loading the word list" })).toBeTruthy();
    a.unmount();
    mount(<WordsView />);
    expect(await screen.findByText("word-a")).toBeTruthy();
    expect(screen.getByText("Two phrases proposed")).toBeTruthy();
    expect(screen.getAllByText("Would change 12 descriptions").length).toBeGreaterThan(0);
  });
  it("says no word proposed when empty", async () => {
    m.terms.mockResolvedValue({ items: [], next: null, proposed: 0 });
    mount(<WordsView />);
    expect(await screen.findByText("No word proposed")).toBeTruthy();
  });
  it("offers a retry after an error", async () => {
    m.terms.mockRejectedValueOnce(new Error("down"));
    mount(<WordsView />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("word-a")).toBeTruthy();
  });
  it("opens the add word sheet and proposes a word", async () => {
    mount(<WordsView />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a word" }));
    const w = await screen.findByLabelText("Word as written");
    fireEvent.change(w, { target: { value: "stainless" } });
    fireEvent.change(screen.getByLabelText("Governed phrase"), { target: { value: "SS" } });
    fireEvent.click(screen.getByRole("button", { name: "Propose the word" }));
    await waitFor(() => expect(m.propose).toHaveBeenCalledWith(expect.objectContaining({ term: "stainless", preferred: "SS" })));
  });
});

describe("StandardsView", () => {
  it("loads, then lists standards with state", async () => {
    m.tpls.mockReturnValueOnce(new Promise(() => undefined));
    const a = mount(<StandardsView />);
    expect(screen.getByRole("status", { name: "Loading the standards" })).toBeTruthy();
    a.unmount();
    mount(<StandardsView />);
    expect(await screen.findByText("Raw material standard")).toBeTruthy();
    expect(screen.getByText("Active one")).toBeTruthy();
  });
  it("says no description standard yet when empty", async () => {
    m.tpls.mockResolvedValue({ items: [] });
    mount(<StandardsView />);
    expect(await screen.findByText("No description standard yet")).toBeTruthy();
  });
  it("offers a retry after an error", async () => {
    m.tpls.mockRejectedValueOnce(new Error("down"));
    mount(<StandardsView />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Raw material standard")).toBeTruthy();
  });
});

describe("UnitsView", () => {
  it("shows a loading state first", () => {
    m.units.mockReturnValue(new Promise(() => undefined));
    mount(<UnitsView />);
    expect(screen.getByRole("status", { name: "Loading the units" })).toBeTruthy();
  });
  it("reads units from the system and lists extra unit words", async () => {
    mount(<UnitsView />);
    expect(await screen.findByText("Units are read from this system's own unit tables")).toBeTruthy();
    expect(screen.getByText("kilo")).toBeTruthy();
  });
  it("says when the built-in list is used, and when there is no extra unit word", async () => {
    m.units.mockResolvedValue({ source: "built_in", units: [], dimensions: [], languages: [], synonyms: [] });
    mount(<UnitsView />);
    expect(await screen.findByText("This system's unit tables were not read. The built-in list is used.")).toBeTruthy();
    expect(screen.getByText("No extra unit word")).toBeTruthy();
  });
  it("offers a retry after an error", async () => {
    m.units.mockRejectedValueOnce(new Error("down"));
    mount(<UnitsView />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("kilo")).toBeTruthy();
  });
});
