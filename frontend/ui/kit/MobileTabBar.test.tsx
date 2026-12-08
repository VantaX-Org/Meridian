import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { fireEvent, render, renderHook, screen } from "@testing-library/react";
import { MobileTabBar } from "./MobileTabBar";
import { usePhone } from "./usePhone";
import { stubPhone } from "@/ui/testing/phone-stub";

let undo: () => void = () => undefined;
afterEach(() => undo());

const tabs = [
  { id: "home", label: "Home", href: "/", icon: "home", active: true },
  { id: "find", label: "Findings", href: "/work/findings", icon: "flag", count: 120 },
];

describe("usePhone", () => {
  it("is true at 390px and false at 1024px", () => {
    undo = stubPhone(390);
    expect(renderHook(() => usePhone()).result.current).toBe(true);
    undo();
    undo = stubPhone(1024);
    expect(renderHook(() => usePhone()).result.current).toBe(false);
  });
});

describe("MobileTabBar", () => {
  beforeEach(() => { undo = stubPhone(390); });
  it("marks the active tab, caps a big count and opens More", () => {
    render(<MobileTabBar label="Phone navigation" tabs={tabs} more={{ label: "More", items: [{ id: "x", label: "Settings", href: "/settings" }] }} />);
    expect(screen.getByRole("navigation", { name: "Phone navigation" })).toBeTruthy();
    expect(screen.getByText("Home").closest("a")?.getAttribute("aria-current")).toBe("page");
    expect(screen.getByText("99+")).toBeTruthy();
    expect(screen.queryByText("Settings")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(screen.getByText("Settings")).toBeTruthy();
    expect(screen.getByRole("menu", { name: "More" }).className).toContain("mx-mtabs-m");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByText("Settings")).toBeNull();
  });
});
