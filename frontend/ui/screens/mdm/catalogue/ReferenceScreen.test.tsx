import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import * as ref from "@/lib/api/v2/reference-data";
import { ReferenceScreen } from "./ReferenceScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/reference-data", async (orig) => ({ ...(await orig<typeof ref>()), getRefLists: vi.fn(), proposeMapping: vi.fn() }));

const real = await vi.importActual<typeof ref>("@/lib/api/v2/reference-data");

beforeEach(() => {
  stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm/reference?fixture=1");
  vi.mocked(ref.getRefLists).mockReset().mockImplementation(real.getRefLists);
  vi.mocked(ref.proposeMapping).mockReset().mockResolvedValue({} as Awaited<ReturnType<typeof ref.proposeMapping>>);
});

const show = () => renderWithQuery(<AletheiaProvider><ReferenceScreen /></AletheiaProvider>);

describe("ReferenceScreen", () => {
  it("lists the code lists and proposes a mapping", async () => {
    show();
    expect(await screen.findByRole("group", { name: "Code lists" })).toBeTruthy();
    const propose = await screen.findByRole("button", { name: "Propose" }) as HTMLButtonElement;
    expect(propose.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Source code"), { target: { value: "A1" } });
    fireEvent.change(screen.getByLabelText("Target code"), { target: { value: "B1" } });
    fireEvent.click(propose);
    await waitFor(() => expect(ref.proposeMapping).toHaveBeenCalledWith(expect.objectContaining({ source_code: "A1", target_code: "B1" })));
  });

  it("says when there are no code lists", async () => {
    vi.mocked(ref.getRefLists).mockResolvedValue({ target_label: "S/4HANA", lists: [] } as unknown as Awaited<ReturnType<typeof ref.getRefLists>>);
    show();
    expect(await screen.findByText("No code lists")).toBeTruthy();
    expect(screen.getByText("Pick a code list")).toBeTruthy();
  });

  it("shows an error and retries", async () => {
    vi.mocked(ref.getRefLists).mockRejectedValueOnce(new Error("down"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("group", { name: "Code lists" })).toBeTruthy();
  });
});
