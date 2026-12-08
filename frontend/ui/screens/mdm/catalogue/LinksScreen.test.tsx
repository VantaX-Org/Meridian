import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import * as links from "@/lib/api/v2/links";
import { LinksScreen } from "./LinksScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/links", async (orig) => ({ ...(await orig<typeof links>()), getLinks: vi.fn(), getLinkTypes: vi.fn() }));

const real = await vi.importActual<typeof links>("@/lib/api/v2/links");

beforeEach(() => {
  stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm/links?fixture=1");
  vi.mocked(links.getLinks).mockReset().mockImplementation(real.getLinks);
  vi.mocked(links.getLinkTypes).mockReset().mockImplementation(real.getLinkTypes);
});

const show = () => renderWithQuery(<AletheiaProvider><LinksScreen /></AletheiaProvider>);

describe("LinksScreen", () => {
  it("lists links and link types and filters by record", async () => {
    show();
    expect(await screen.findByRole("group", { name: "Links" })).toBeTruthy();
    expect(await screen.findByRole("group", { name: "Link types" })).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Record key"), { target: { value: "123" } });
    await waitFor(() => expect(links.getLinks).toHaveBeenLastCalledWith({ domain: undefined, key: "123" }));
  });

  it("says when there are no links and no link types", async () => {
    vi.mocked(links.getLinks).mockResolvedValueOnce({ relationships: [], total: 0 } as unknown as Awaited<ReturnType<typeof links.getLinks>>);
    vi.mocked(links.getLinkTypes).mockResolvedValueOnce([]);
    show();
    expect(await screen.findByText("No links found")).toBeTruthy();
    expect(await screen.findByText("No link types")).toBeTruthy();
  });

  it("shows an error and retries", async () => {
    vi.mocked(links.getLinks).mockRejectedValueOnce(new Error("down"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("group", { name: "Links" })).toBeTruthy();
  });
});
