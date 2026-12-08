import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Maps } from "./Maps";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/load/maps?fixture=1");
});
afterEach(() => undo());

describe("Maps", () => {
  it("renders its title and real rows in fixture mode", async () => {
    renderScreen(<Maps />);
    expect(await screen.findByRole("heading", { level: 1, name: "Field and value maps" })).toBeTruthy();
    expect((await screen.findAllByRole("row")).length).toBeGreaterThan(0);
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });
  it("opens with a summary rail of mapped and confirmed fields", async () => {
    renderScreen(<Maps />);
    expect(await screen.findByText("Fields confirmed")).toBeTruthy();
    expect(screen.getByText("Values waiting for approval")).toBeTruthy();
  });
  it("shows the customer's field names for the object on the Customer fields tab", async () => {
    renderScreen(<Maps />);
    fireEvent.click(await screen.findByRole("tab", { name: /Customer fields/ }));
    expect(await screen.findByRole("columnheader", { name: "Customer field" })).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: "Standard field" })).toBeTruthy();
  });
  it("asks before deleting a mapping from the row menu", async () => {
    renderScreen(<Maps />);
    const more = await screen.findAllByRole("button", { name: "More actions" });
    fireEvent.click(more[0]);
    fireEvent.click(screen.getAllByRole("menuitem").find((m) => m.hasAttribute("data-danger"))!);
    expect(await screen.findByRole("alertdialog", { name: "Delete this field mapping?" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });
});
