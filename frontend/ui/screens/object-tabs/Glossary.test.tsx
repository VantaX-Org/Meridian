import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import type { GlossaryTermSummary } from "@/types/api";
import { MODULE, fakeRun, q, renderTab } from "./testkit";
import { Glossary } from "./Glossary";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ g: {} as Record<string, unknown>, query: "" }));
vi.mock("@/lib/v2/mdm-queries", async (orig) => ({ ...(await orig<object>()), useGlossary: (_m: string, query: string) => { s.query = query; return s.g; } }));

const term = (id: string, status: GlossaryTermSummary["status"]): GlossaryTermSummary => ({ id, sap_table: "MARA", sap_field: `F${id}`, technical_name: `F${id}`, business_name: `Term ${id}`, domain: "CHAR", mandatory_for_s4hana: true, status, ai_drafted: false, last_reviewed_at: null, review_cycle_days: 90, linked_rules_count: 2 });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); s.query = ""; });
afterEach(() => undo());

describe("Glossary tab", () => {
  it("lists the terms and passes the search to the query", () => {
    s.g = q({ terms: [term("1", "active"), term("2", "deprecated")], total: 2 });
    renderTab(<Glossary o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getAllByText("Term 1").length).toBeGreaterThan(0);
    expect(screen.getByText("1 of 2 terms are active.")).toBeTruthy();
    fireEvent.change(screen.getAllByLabelText("Search the glossary")[0], { target: { value: "MATKL" } });
    expect(s.query).toBe("MATKL");
  });

  it("says when the object has no terms, and when nothing matches", () => {
    s.g = q({ terms: [], total: 0 });
    renderTab(<Glossary o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("No glossary terms for this object yet.")).toBeTruthy();
    fireEvent.change(screen.getAllByLabelText("Search the glossary")[0], { target: { value: "x" } });
    expect(screen.getByText("No glossary term matches.")).toBeTruthy();
  });

  it("shows loading, and an error whose retry refetches", () => {
    s.g = q(undefined, { isLoading: true });
    const { unmount } = renderTab(<Glossary o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByLabelText("Loading the glossary")).toBeTruthy();
    unmount();
    s.g = q(undefined, { isError: true });
    renderTab(<Glossary o={fakeRun()} system="s1" module={MODULE} />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.g.refetch).toHaveBeenCalled();
  });
});
