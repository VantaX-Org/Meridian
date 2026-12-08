import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import * as mdm from "@/lib/api/v2/mdm";
import { GlossaryScreen } from "./GlossaryScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/mdm", async (orig) => ({ ...(await orig<typeof mdm>()), getGlossary: vi.fn(), getObjectOwners: vi.fn(), populateGlossary: vi.fn() }));

const real = await vi.importActual<typeof mdm>("@/lib/api/v2/mdm");

beforeEach(() => {
  stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm/glossary?fixture=1");
  vi.mocked(mdm.getGlossary).mockReset().mockImplementation(real.getGlossary);
  vi.mocked(mdm.getObjectOwners).mockReset().mockImplementation(real.getObjectOwners);
  vi.mocked(mdm.populateGlossary).mockReset().mockResolvedValue({ created: 3 } as Awaited<ReturnType<typeof mdm.populateGlossary>>);
});

const show = () => renderWithQuery(<AletheiaProvider><GlossaryScreen /></AletheiaProvider>);

describe("GlossaryScreen", () => {
  it("lists the terms and fills the glossary from the rule library", async () => {
    show();
    expect(await screen.findByRole("group", { name: "Terms" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Fill from rule library" }));
    await waitFor(() => expect(mdm.populateGlossary).toHaveBeenCalled());
  });

  it("says when there are no terms and no owners", async () => {
    vi.mocked(mdm.getGlossary).mockResolvedValueOnce({ terms: [], total: 0 } as unknown as Awaited<ReturnType<typeof mdm.getGlossary>>);
    vi.mocked(mdm.getObjectOwners).mockResolvedValueOnce([]);
    show();
    expect(await screen.findByText("No terms yet")).toBeTruthy();
    expect(await screen.findByText("No owners set")).toBeTruthy();
    expect(screen.getByText("Pick a term")).toBeTruthy();
  });

  it("shows an error and retries", async () => {
    vi.mocked(mdm.getGlossary).mockRejectedValueOnce(new Error("down"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("group", { name: "Terms" })).toBeTruthy();
  });
});
