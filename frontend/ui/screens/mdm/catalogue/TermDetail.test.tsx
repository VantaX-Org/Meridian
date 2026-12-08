import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import * as mdm from "@/lib/api/v2/mdm";
import { TermDetail } from "./TermDetail";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/mdm", async (orig) => ({ ...(await orig<typeof mdm>()), getGlossaryTermDetail: vi.fn(), updateTerm: vi.fn() }));

const real = await vi.importActual<typeof mdm>("@/lib/api/v2/mdm");

beforeEach(() => {
  stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/x?fixture=1");
  vi.mocked(mdm.getGlossaryTermDetail).mockReset().mockImplementation(real.getGlossaryTermDetail);
  vi.mocked(mdm.updateTerm).mockReset().mockResolvedValue({ status: "ok", changes: 1 });
});

describe("TermDetail", () => {
  it("shows the term with the rules that cite it and saves an edit", async () => {
    renderWithQuery(<TermDetail id="gt-meins" />);
    expect(await screen.findByRole("group", { name: "Rules that cite this term" })).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Business name"), { target: { value: "Base unit" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(mdm.updateTerm).toHaveBeenCalledWith("gt-meins", { business_name: "Base unit", business_definition: undefined }));
  });

  it("says when no rule cites the term", async () => {
    const d = await real.getGlossaryTermDetail("gt-meins");
    vi.mocked(mdm.getGlossaryTermDetail).mockResolvedValueOnce({ ...d, linked_rules: [] });
    renderWithQuery(<TermDetail id="gt-meins" />);
    expect(await screen.findByText("No rules cite this term")).toBeTruthy();
  });

  it("shows an error and retries", async () => {
    vi.mocked(mdm.getGlossaryTermDetail).mockRejectedValueOnce(new Error("down"));
    renderWithQuery(<TermDetail id="gt-meins" />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("group", { name: "Rules that cite this term" })).toBeTruthy();
  });
});
