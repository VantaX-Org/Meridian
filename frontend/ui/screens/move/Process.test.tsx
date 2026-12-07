import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderScreen } from "../load/test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Process } from "./Process";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/process-designer", async (orig) => ({ ...(await orig<object>()), listModels: vi.fn().mockResolvedValue([]) }));

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/map/process?fixture=1");
});
afterEach(() => undo());

describe("Process", () => {
  it("renders the title, the one primary action and no middle dot", async () => {
    renderScreen(<Process />);
    expect(await screen.findByRole("heading", { level: 1, name: "Process" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Fix the top cause" })).toBeTruthy();
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });
});
